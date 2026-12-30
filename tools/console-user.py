#!/usr/bin/env python3
"""
웹 콘솔 계정 관리 (SQLite: var/console.db)

  python3 tools/console-user.py add user01 --name "교육생01"
  python3 tools/console-user.py add admin2 --role admin --name "관리자2"
  python3 tools/console-user.py passwd user01
  python3 tools/console-user.py disable user01          # 즉시 차단
  python3 tools/console-user.py enable  user01
  python3 tools/console-user.py unlock  user01          # 로그인 잠금 해제
  python3 tools/console-user.py del user01
  python3 tools/console-user.py list

계정 종류
  admin : 모든 단원 + 계정·랩 관리 + 해설 열람
  user  : 순서대로 열리는 단원
"""
import argparse
import getpass
import secrets
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "console"))
import auth
import db
import passwords


def ask_password(user):
    """정책을 통과할 때까지 다시 묻는다."""
    print(f"  비밀번호 규칙: {passwords.policy_text()}")
    while True:
        pw = getpass.getpass(f"{user} 비밀번호 (비우면 자동 생성): ")
        if not pw:
            pw = passwords.generate()
            print(f"  생성된 비밀번호: {pw}   ← 본인에게 전달할 것")
            return pw
        errs = passwords.validate(pw, user)
        if not errs:
            if getpass.getpass("  한 번 더: ") != pw:
                print("  두 번 입력이 다르다. 다시.")
                continue
            return pw
        for e in errs:
            print(f"  · {e}")


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("add", help="계정 추가")
    a.add_argument("username")
    a.add_argument("--role", default="user", choices=["user", "admin"])
    a.add_argument("--name", default="")
    for c, h in [("passwd", "비밀번호 변경"), ("del", "삭제"),
                 ("disable", "즉시 차단"), ("enable", "차단 해제"),
                 ("unlock", "로그인 잠금 해제")]:
        p = sub.add_parser(c, help=h)
        p.add_argument("username")
    sub.add_parser("list", help="목록")
    args = ap.parse_args()

    db.init()

    if args.cmd == "list":
        users = db.list_users()
        if not users:
            print("등록된 계정이 없다.  console-user.py add <id>")
            return
        print(f"  {'계정':14s} {'종류':8s} {'상태':16s} {'마지막 로그인':20s} 이름")
        for u in users:
            state = "차단" if u["disabled"] else ("변경필요" if u["must_change_password"] else "정상")
            lock = db.locked_seconds(u["username"])
            if lock:
                state += f" (잠김 {lock // 60}분{lock % 60}초)"
            print(f"  {u['username']:14s} {auth.ROLE_LABEL[u['role']]:8s} "
                  f"{state:16s} {u['last_login'] or '-':20s} {u['name']}")
        print(f"\n  DB: {db.DB_PATH}")
        return

    if args.cmd == "add":
        okname, why = auth.valid_username(args.username)
        if not okname:
            sys.exit(f"거부: {why}")
        if db.get_user(args.username):
            sys.exit(f"이미 있는 계정: {args.username}")
        try:
            db.add_user(args.username, auth.hash_password(ask_password(args.username)),
                        role=args.role, name=args.name)
        except sqlite3.IntegrityError as e:
            sys.exit(f"추가 실패: {e}")
        print(f"추가됨: {args.username} ({args.role})")
        return

    if not db.get_user(args.username):
        sys.exit(f"없는 계정: {args.username}")

    if args.cmd == "passwd":
        db.set_password(args.username, auth.hash_password(ask_password(args.username)))
        print("변경됨")
    elif args.cmd == "unlock":
        db.clear_failures(args.username)
        print("로그인 잠금 해제됨")
    elif args.cmd in ("disable", "enable"):
        if args.cmd == "disable" and db.count_admins(exclude=args.username) == 0 \
                and db.get_user(args.username)["role"] == "admin":
            sys.exit("마지막 관리자 계정은 막을 수 없다")
        db.set_disabled(args.username, args.cmd == "disable")
        print(f"{args.username} {'차단됨' if args.cmd == 'disable' else '차단 해제'}. "
              f"진행 중인 세션도 즉시 막힌다.")
    elif args.cmd == "del":
        if db.get_user(args.username)["role"] == "admin" \
                and db.count_admins(exclude=args.username) == 0:
            sys.exit("마지막 관리자 계정은 지울 수 없다")
        db.delete_user(args.username)
        print("삭제됨")


if __name__ == "__main__":
    main()
