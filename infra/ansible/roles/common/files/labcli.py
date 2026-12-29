"""스위치와 라우터의 명령창(switch-cli · router-cli)이 함께 쓰는 입력기와 오류."""
import os
import pwd
import re
import select
import shutil
import signal
import subprocess
import sys
import termios
import tty
import unicodedata


class CliError(Exception):
    pass


class Bad(CliError):
    """어디까지 읽었는지 함께 들고 있는 문법 오류."""

    def __init__(self, at, kind, line):
        self.at, self.kind, self.line = at, kind, line
        super().__init__({"ambiguous": f'% Ambiguous command:  "{line.strip()}"',
                          "incomplete": "% Incomplete command."}.get(kind, "% Invalid input detected at '^' marker."))


def signals(how):
    """명령창은 Ctrl-Z 로 멈추거나 Ctrl-\\ 로 죽지 않는다. 띄우는 프로그램에서는 되돌린다."""
    for s in (signal.SIGTSTP, signal.SIGQUIT):
        signal.signal(s, how)


def shell(name):
    """리눅스 셸을 연다."""
    u = os.environ.get("SUDO_USER")
    print(f"리눅스 셸입니다. exit 를 치면 {name} 명령창으로 돌아갑니다.", flush=True)
    env, cwd, argv = {**os.environ, "LAB_SHELL": "1"}, None, ["bash", "-li"]
    if u and not os.geteuid():
        cwd = pwd.getpwnam(u).pw_dir
        env.update(HOME=cwd, USER=u, LOGNAME=u)
        argv = ["runuser", "-u", u, "--", *argv]             # -l 은 터미널을 떼어 놓아 Ctrl-C 가 셸까지 끝낸다
    old = signal.signal(signal.SIGINT, signal.SIG_IGN)
    try:
        subprocess.run(argv, env=env, cwd=cwd,
                       preexec_fn=lambda: (signals(signal.SIG_DFL), signal.signal(signal.SIGINT, signal.SIG_DFL)))
    finally:
        signal.signal(signal.SIGINT, old)


def child(argv, ed=None):
    """프로그램을 띄우고 끝날 때까지 기다린다.

    멈추는 키는 Cisco 의 Ctrl-Shift-6 과 Ctrl-C 다. 그동안 친 다른 글자는 다음 명령으로 남긴다.
    """
    sys.stdout.flush()
    tty_in = ed is not None and sys.stdin.isatty()
    try:
        p = subprocess.Popen(argv, stdin=subprocess.DEVNULL, start_new_session=True,
                             preexec_fn=lambda: signals(signal.SIG_DFL))
    except FileNotFoundError:
        raise CliError(f"% {argv[0]} 이(가) 없습니다.")
    old = termios.tcgetattr(0) if tty_in else None
    try:
        if tty_in:
            new = termios.tcgetattr(0)
            new[3] &= ~(termios.ICANON | termios.ECHO | termios.ISIG)
            termios.tcsetattr(0, termios.TCSADRAIN, new)
        stops = 0
        while p.poll() is None:
            if not tty_in:
                p.wait()
            elif select.select([0], [], [], 0.05)[0]:
                got = os.read(0, 4096)
                if not got:
                    p.terminate()
                    break
                if re.search(rb"[\x03\x1e]", got):
                    stops += 1
                    p.send_signal(signal.SIGINT if stops < 3 else signal.SIGKILL)
                    got = re.split(rb"[\x03\x1e]", got)[-1]
                    ed.rest = b""
                ed.rest += got
    except KeyboardInterrupt:
        p.send_signal(signal.SIGINT)
    finally:
        p.wait()
        if tty_in:
            termios.tcsetattr(0, termios.TCSADRAIN, old)


def width(s):
    return sum(2 if unicodedata.east_asian_width(ch) in "WF" else 0 if unicodedata.combining(ch) else 1 for ch in s)


class Editor:
    """한 줄 입력기. `?` 를 치는 순간 도움말이 나와야 해서 readline 을 쓰지 않는다."""

    def __init__(self, cli):
        self.cli, self.past, self.leave, self.rest = cli, [], False, b""
        signals(signal.SIG_IGN)

    def byte(self):
        if not self.rest:
            self.rest = os.read(0, 4096)
            if not self.rest:
                raise EOFError
        b, self.rest = self.rest[:1], self.rest[1:]
        return b

    def key(self):
        b = self.byte()
        if b == b"\x1b":
            seq = self.byte()
            if seq in (b"[", b"O"):
                while True:
                    c = self.byte()
                    seq += c
                    if c.isalpha() or c == b"~":
                        break
            return "esc" + seq.decode("latin1")
        n = 1 if b[0] < 0xC0 else 2 if b[0] < 0xE0 else 3 if b[0] < 0xF0 else 4
        while len(b) < n:
            b += self.byte()
        return b.decode("utf-8", "replace")

    def draw(self):
        """입력이 화면보다 길면 커서가 보이는 만큼만 옆으로 밀어 그린다."""
        room = max(shutil.get_terminal_size().columns - len(self.cli.prompt) - 1, 10)
        a = 0
        while width(self.buf[a:self.pos]) > room:
            a += 1
        b = len(self.buf)
        while width(self.buf[a:b]) > room:
            b -= 1
        back = width(self.buf[self.pos:b])
        self.put("\r\x1b[K" + self.cli.prompt + self.buf[a:b] + (f"\x1b[{back}D" if back else ""))

    @staticmethod
    def put(s):
        sys.stdout.write(s)
        sys.stdout.flush()

    def help(self):
        head = self.buf[:self.pos]
        self.put("?\r\n")
        try:
            _, opts = self.cli.options(head)
            if not opts:
                raise Bad(len(head), "invalid", head)
            w = max(map(len, opts)) + 2
            self.put("".join(f"  {k:<{w}}{v}".rstrip() + "\r\n" for k, v in opts.items()))
        except Bad as e:
            mark = " " * (len(self.cli.prompt) + width(head[:e.at])) + "^\r\n" if e.kind == "invalid" else ""
            self.put(mark + str(e) + "\r\n")
        self.draw()

    def complete(self):
        try:
            last, opts = self.cli.options(self.buf[:self.pos])
        except Bad:
            return
        words = [k for k in opts if last and k.startswith(last.lower())]
        if len(words) == 1:
            self.buf = self.buf[:self.pos - len(last)] + words[0] + " " + self.buf[self.pos:].lstrip()
            self.pos += len(words[0]) - len(last) + 1
            self.draw()

    def read(self):
        self.leave = False                  # 설정 모드에서 Ctrl-C · Ctrl-Z 를 쳤다
        if not sys.stdin.isatty():
            line = sys.stdin.readline()
            if line:
                print(self.cli.prompt + line.rstrip("\n"))
            return line.rstrip("\n") if line else None
        old = termios.tcgetattr(0)
        tty.setraw(0, termios.TCSADRAIN)
        try:
            return self.edit()
        except EOFError:
            return None
        finally:
            termios.tcsetattr(0, termios.TCSADRAIN, old)

    def edit(self):
        self.buf, self.pos = "", 0
        at, draft = len(self.past), ""
        self.draw()
        while True:
            k = self.key()
            if k in "\r\n":
                self.pos = len(self.buf)
                self.draw()
                self.put("\r\n")
                if self.buf.strip() and (not self.past or self.past[-1] != self.buf):
                    self.past.append(self.buf)
                return self.buf
            if k == "?" and not re.match(r"\s*desc\w*\s", self.buf):
                self.help()
                continue
            if k == "\t":
                self.complete()
                continue
            if k == "\x1a":                                      # Ctrl-Z
                self.put("^Z\r\n")
                self.leave = "(config" in self.cli.prompt
                return self.buf if self.leave else ""            # 설정 모드에서는 치던 줄도 실행한다
            if k == "\x03":                                      # Ctrl-C
                self.put("^C\r\n")
                self.leave = "(config" in self.cli.prompt
                return ""
            if k == "\x04":                                      # Ctrl-D
                k = "esc[3~"
            if k in ("\x7f", "\x08"):
                if self.pos:
                    self.buf = self.buf[:self.pos - 1] + self.buf[self.pos:]
                    self.pos -= 1
            elif k == "esc[3~":
                self.buf = self.buf[:self.pos] + self.buf[self.pos + 1:]
            elif k in ("esc[D", "escOD", "\x02"):
                self.pos = max(self.pos - 1, 0)
            elif k in ("esc[C", "escOC", "\x06"):
                self.pos = min(self.pos + 1, len(self.buf))
            elif k in ("esc[H", "escOH", "esc[1~", "\x01"):
                self.pos = 0
            elif k in ("esc[F", "escOF", "esc[4~", "\x05"):
                self.pos = len(self.buf)
            elif k in ("esc[A", "escOA", "\x10", "esc[B", "escOB", "\x0e"):
                step = -1 if k in ("esc[A", "escOA", "\x10") else 1
                if not 0 <= at + step <= len(self.past):
                    continue
                if at == len(self.past):
                    draft = self.buf
                at += step
                self.buf = draft if at == len(self.past) else self.past[at]
                self.pos = len(self.buf)
            elif k in ("\x15", "\x18"):                          # Ctrl-U
                self.buf, self.pos = self.buf[self.pos:], 0
            elif k == "\x0b":                                    # Ctrl-K
                self.buf = self.buf[:self.pos]
            elif k == "\x17":                                    # Ctrl-W
                a = re.sub(r"\S+\s*$", "", self.buf[:self.pos])
                self.buf, self.pos = a + self.buf[self.pos:], len(a)
            elif k in ("\x0c", "\x12"):                          # Ctrl-L · Ctrl-R: 치던 줄을 다시 보여 준다
                self.put("\r\n")
            elif k in ("escb", "escB"):                          # Esc B · Esc F · Esc D: 낱말 단위
                self.pos = len(re.sub(r"\S+\s*$", "", self.buf[:self.pos]))
            elif k in ("escf", "escF"):
                self.pos += re.match(r"\s*\S*", self.buf[self.pos:]).end()
            elif k in ("escd", "escD"):
                self.buf = self.buf[:self.pos] + re.sub(r"^\s*\S*", "", self.buf[self.pos:])
            elif len(k) == 1 and k.isprintable():
                self.buf = self.buf[:self.pos] + k + self.buf[self.pos:]
                self.pos += 1
            else:
                continue
            self.draw()
