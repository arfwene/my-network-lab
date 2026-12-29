# 라우터에 접속하면 셸 대신 IOS 형식 명령창을 연다. exit 를 치면 접속이 끝난다.
# 명령창이 열리지 않으면 리눅스 셸이 그대로 남는다.
case $- in *i*)
  if [ -t 0 ] && [ -z "${LAB_SHELL:-}" ] && [ "$(id -u)" != 0 ]; then
    sudo -n /usr/local/bin/router-cli && exit
  fi ;;
esac
