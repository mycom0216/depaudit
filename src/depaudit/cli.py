"""종료 코드: 0 정상, 1 --fail-on 기준 이상 발견, 2 입력 오류."""
from __future__ import annotations
import argparse
import sys

from .parser import ParseError, parse_file
from .report import to_json, to_markdown
from .rules import RANK, Policy, check


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    p = argparse.ArgumentParser(prog="depaudit")
    sub = p.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("check", help="의존성 파일 점검 (오프라인)")
    c.add_argument("files", nargs="+")
    c.add_argument("--policy", help="라이선스 정책 JSON")
    c.add_argument("--format", choices=("md", "json"), default="md")
    c.add_argument("--fail-on", choices=("low", "medium", "high"))
    args = p.parse_args(argv)

    try:
        # 모든 입력을 같은 의존성 모델로 모은 뒤 정책 파일은 요청된 경우에만 읽는다.
        deps = [d for f in args.files for d in parse_file(f)]
        policy = None
        if args.policy:
            try:
                with open(args.policy, encoding="utf-8") as fh:
                    policy = Policy.from_json(fh.read())
            except (OSError, ValueError) as e:
                raise ParseError(f"정책 파일 오류: {e}") from e
    except ParseError as e:
        print(f"오류: {e}", file=sys.stderr)
        return 2

    # 판정과 출력 형식을 분리한다. 발견 내용은 먼저 출력하고 종료 코드는 CI 등 호출자의 판정에 쓴다.
    findings = check(deps, policy)
    render = to_json if args.format == "json" else to_markdown
    print(render(findings, args.files, len(deps)), end="")
    if args.fail_on:
        limit = RANK[args.fail_on.upper()]
        if any(RANK[f.severity] >= limit for f in findings):
            return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
