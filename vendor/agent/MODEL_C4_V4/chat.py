"""Terminal interface; deployment launcher owns the Ollama lifecycle."""
import argparse
import atexit
import readline  # noqa: F401  (line editing and history for input())
import subprocess
import time
import urllib.error
import warnings
import sys
from pathlib import Path

warnings.filterwarnings("ignore")

import config
from assistant import HELP_TEXT, Assistant
from c4_pipeline import server_ready

# Service lifecycle is managed outside this process.


class Progress:
    """Use one transient terminal line; captured transcripts retain labelled statuses."""
    def __init__(self,stream=None):self.stream=stream or sys.stdout;self.active=False
    def __call__(self,message):
        if '실패' in message:
            self.finish();self.stream.write('[기록 알림] '+message+'\n');self.stream.flush();return
        if self.stream.isatty():
            self.stream.write('\r\033[2K[처리 중] '+message);self.active=True
        else:self.stream.write('[처리 중] '+message+'\n')
        self.stream.flush()
    def finish(self):
        if self.active:self.stream.write('\r\033[2K');self.stream.flush();self.active=False


def ensure_server():
    """Ollama is managed by the deployment launcher, never by an engine worker."""
    if not server_ready():
        raise SystemExit(
            f"Ollama is unavailable at {config.OLLAMA_URL}. "
            "Run the deployment launcher and check the Ollama service logs."
        )


def main():
    ap = argparse.ArgumentParser(description="녹조 정보 도우미 (C4)")
    ap.add_argument("--excel", nargs="?", const="", metavar="PATH",
                    help="질문·답변을 엑셀에 기록 (경로 생략 시 logs/qa_records.xlsx)")
    ap.add_argument('--debug',action='store_true',help='기본 답변 아래 개발 정보를 추가 표시')
    args = ap.parse_args()

    ensure_server()
    bot = Assistant()
    debug=args.debug
    if args.excel is not None:
        print(f"엑셀 기록 모드: {bot.start_excel(args.excel or None)}")
    print(f"녹조 정보 도우미 (C4 V4 · {config.LLM_MODEL}) — /help 도움말, /quit 종료\n")
    while True:
        try:
            msg = input("질문[엑셀]> " if bot.recorder else "질문> ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            break
        if not msg:
            continue
        if msg.startswith("/"):
            cmd, _, arg = msg.partition(" ")
            if cmd in ("/quit", "/exit"):
                break
            elif cmd == "/help":
                print(HELP_TEXT)
            elif cmd == "/sites":
                print(bot.sites_text())
            elif cmd == "/state":
                pending = bot.state.pending_request
                print(f"진행 중인 요청: {pending['intent'] if pending else '없음'}")
                if pending:
                    print("필요한 정보: " + "; ".join(pending['clarification_questions']))
                print(f"지점: {bot.site or '-'}, 기준일: {bot.asof or '-'}, 누출 필터: {bot.policy}, "
                      f"실제값 표시: {'on' if bot.show_truth else 'off'}, "
                      f"엑셀 기록: {bot.recorder.path if bot.recorder else '꺼짐'}")
            elif cmd == "/packet":
                print(bot.last_packet or "아직 근거 패킷이 없습니다.")
            elif cmd in ('/근거','/evidence'):
                print(bot.evidence_text(),'\n')
            elif cmd == '/debug':
                option=arg.strip().lower()
                if option in ('on','off'):
                    debug=option=='on';print('개발 정보 자동 표시: '+('켜짐' if debug else '꺼짐'))
                elif option:print('사용법: /debug 또는 /debug on|off')
                else:print(bot.debug_text(),'\n')
            elif cmd == "/truth":
                bot.show_truth = arg.strip() == "on"
                print(f"실제값 표시: {'on' if bot.show_truth else 'off'} (LLM에는 제공되지 않음)")
            elif cmd == "/excel":
                option, _, path = arg.strip().partition(" ")
                if option == "on":
                    print(f"엑셀 기록 시작: {bot.start_excel(path.strip() or None)}")
                elif option == "off":
                    bot.stop_excel()
                    print("엑셀 기록을 멈췄습니다.")
                else:
                    print(f"엑셀 기록: {bot.recorder.path if bot.recorder else '꺼짐'}  (/excel on [경로], /excel off)")
            elif cmd == "/reset":
                bot.reset()
                print("대화 상태를 초기화했습니다.")
            else:
                print("알 수 없는 명령입니다. /help")
            continue
        try:
            progress=Progress()
            try:resp=bot.ask(msg,progress=progress)
            finally:progress.finish()
            print(resp.screen_text, "\n")
            if debug:print(bot.debug_text(),'\n')
        except urllib.error.URLError as e:
            print(f"[오류] LLM 서버 연결 오류: {e}. ~/ollama/start_ollama.sh 로 서버를 시작하세요.\n")
        except (ValueError, OSError) as e:
            print(f"[오류] 요청을 처리하지 못했습니다: {e}\n")


if __name__ == "__main__":
    main()
