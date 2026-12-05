from __future__ import annotations
import json
from collections import Counter
from dataclasses import asdict

from .rules import SEVERITIES, Finding


# 발견이 없는 등급에도 0을 채워 JSON 소비자와 Markdown 표가 같은 요약 구조를 사용한다.
def summarize(findings: list[Finding]) -> dict:
    c = Counter(f.severity for f in findings)
    return {s: c.get(s, 0) for s in reversed(SEVERITIES)}


def to_json(findings: list[Finding], files: list[str], dep_count: int) -> str:
    return json.dumps({"files": files, "dependencies": dep_count,
                       "summary": summarize(findings),
                       "findings": [asdict(f) for f in findings]},
                      ensure_ascii=False, indent=2)


def to_markdown(findings: list[Finding], files: list[str], dep_count: int) -> str:
    s = summarize(findings)
    lines = ["# DepAudit 리포트", "",
             f"- 검사 파일: {', '.join(files)}",
             f"- 의존성 수: {dep_count}",
             f"- 발견: HIGH {s['HIGH']} / MEDIUM {s['MEDIUM']} / LOW {s['LOW']}", ""]
    if not findings:
        lines.append("발견된 문제가 없습니다.")
        return "\n".join(lines) + "\n"
    lines += ["| 심각도 | 규칙 | 패키지 | 위치 | 설명 |", "|---|---|---|---|---|"]
    for f in findings:
        # npm에 줄 정보가 없는 경우 파일만 표시하고, 설명 속 파이프는 표의 셀 구분자로 오해되지 않도록 이스케이프한다.
        loc = f"{f.file}:{f.line}" if f.line else f.file
        msg = f.message.replace("|", "\\|")
        lines.append(f"| {f.severity} | {f.rule} | {f.name} | {loc} | {msg} |")
    return "\n".join(lines) + "\n"
