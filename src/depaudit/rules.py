"""점검 규칙. 모든 판정은 입력 파일과 정책 JSON만으로 이루어진다(오프라인)."""
from __future__ import annotations
import json
import re
from collections import defaultdict
from dataclasses import dataclass, field

from .parser import Dep

SEVERITIES = ("LOW", "MEDIUM", "HIGH")
RANK = {s: i for i, s in enumerate(SEVERITIES)}

DEV_HINTS = frozenset({
    "pytest", "mypy", "black", "flake8", "ruff", "isort", "tox", "coverage", "pylint",
    "eslint", "jest", "mocha", "prettier", "nodemon", "ts-node", "typescript",
    "webpack-dev-server", "@types/node", "vitest", "cypress",
})


@dataclass(frozen=True)
class Finding:
    rule: str
    severity: str
    name: str
    file: str
    line: int
    message: str
    spec: str = ""


@dataclass
class Policy:
    allowed: set = field(default_factory=set)
    denied: set = field(default_factory=set)
    licenses: dict = field(default_factory=dict)

    @classmethod
    # 정책 쪽 이름과 라이선스 목록을 소문자로 맞춰 문자열 대소문자가 판단을 바꾸지 않게 한다.
    def from_json(cls, text: str) -> "Policy":
        data = json.loads(text)
        if not isinstance(data, dict):
            raise ValueError("정책 JSON 최상위는 객체여야 합니다")
        lic = data.get("licenses", {})
        if not isinstance(lic, dict):
            raise ValueError("licenses는 {패키지: 라이선스} 객체여야 합니다")
        return cls({x.lower() for x in data.get("allowed", [])},
                   {x.lower() for x in data.get("denied", [])},
                   {k.lower(): str(v) for k, v in lic.items()})


# 정확히 고정된 버전, 범위와 하한만 있는 버전을 서로 다른 재현성 위험으로 본다.
def _pip_pin_level(spec: str) -> tuple[str, str] | None:
    s = spec.strip()
    if not s:
        return "HIGH", "버전이 지정되지 않았습니다"
    if re.fullmatch(r"===?\s*[\w.+!-]+", s):
        return None
    if "==" in s and "*" in s:
        return None  # DA003에서 처리
    if s.startswith(("~=", "<", "!=")) or "," in s and "==" not in s:
        return "LOW", f"범위 지정({s})으로 재현성이 낮습니다"
    if s.startswith((">=", ">")):
        return "MEDIUM", f"하한만 지정({s})되어 상위 버전이 무제한 허용됩니다"
    return "MEDIUM", f"고정되지 않은 버전 지정({s})"


# npm 버전 문법은 pip와 다르므로 별도 분기한다. 와일드카드는 별도 규칙에 맡겨 같은 내용을 두 번 쓰지 않는다.
def _npm_pin_level(spec: str) -> tuple[str, str] | None:
    s = spec.strip().lower()
    if s in ("", "*", "latest", "x", "next"):
        return "HIGH", f"'{spec or '(빈 값)'}'은 어떤 버전이든 허용합니다"
    if re.fullmatch(r"\d+\.\d+\.\d+([-+][\w.-]+)?", s):
        return None
    if re.search(r"(^|\.)[x*](\.|$)", s):
        return None  # DA003
    if s.startswith(("^", "~")):
        return "LOW", f"범위 지정({spec})으로 마이너/패치가 자동 변경됩니다"
    if s.startswith((">=", ">")):
        return "MEDIUM", f"하한만 지정({spec})되어 상위 버전이 무제한 허용됩니다"
    return None


def _is_wildcard(dep: Dep) -> bool:
    s = dep.spec.strip().lower()
    if dep.ecosystem == "pip":
        return "==" in s and "*" in s
    return bool(re.search(r"\d", s)) and bool(re.search(r"(^|\.)[x*](\.|$)", s))


def check(deps: list[Dep], policy: Policy | None = None) -> list[Finding]:
    out: list[Finding] = []
    # 같은 파일 내 중복과 운영/개발 구분 충돌은 서로 다른 질문이므로 기록을 별도로 유지한다.
    seen: dict[tuple, Dep] = {}
    by_file_name: dict[tuple, set] = defaultdict(set)
    for d in deps:
        key = (d.file, d.name)
        by_file_name[key].add(d.kind)
        # 직접 참조를 버전 식에 대입하면 중복·오탐이 생긴다. 전용 결과만 추가하고 다음 선언으로 넘어간다.
        if d.vcs_or_url:
            out.append(Finding("DA004", "HIGH", d.raw_name, d.file, d.line,
                               "git/URL/로컬 경로 의존성: 버전 추적과 무결성 검증이 불가능합니다", d.spec))
            continue
        if key in seen and seen[key].kind == d.kind:
            out.append(Finding("DA002", "MEDIUM", d.raw_name, d.file, d.line,
                               f"같은 파일에 중복 선언됨 (첫 선언: {seen[key].line or '앞쪽'}번째)", d.spec))
        seen.setdefault(key, d)
        if _is_wildcard(d):
            out.append(Finding("DA003", "MEDIUM", d.raw_name, d.file, d.line,
                               f"와일드카드 버전({d.spec})", d.spec))
        else:
            lvl = (_pip_pin_level if d.ecosystem == "pip" else _npm_pin_level)(d.spec)
            if lvl:
                out.append(Finding("DA001", lvl[0], d.raw_name, d.file, d.line, lvl[1], d.spec))
        if d.kind == "prod" and d.name in DEV_HINTS:
            out.append(Finding("DA005", "LOW", d.raw_name, d.file, d.line,
                               "개발 도구로 보이는 패키지가 운영 의존성에 있습니다", d.spec))
    for (file, name), kinds in by_file_name.items():
        if kinds == {"prod", "dev"}:
            d = next(x for x in deps if x.file == file and x.name == name)
            out.append(Finding("DA005", "MEDIUM", d.raw_name, file, d.line,
                               "운영과 개발 의존성에 동시에 선언되어 있습니다", ""))
    if policy is not None:
        out.extend(_license_findings(deps, policy))
    # 가장 심각한 항목을 먼저 보이게 하고 동률 기준을 고정해 실행마다 비교할 수 있게 한다.
    return sorted(out, key=lambda f: (-RANK[f.severity], f.file, f.line, f.rule, f.name))


def _license_findings(deps: list[Dep], policy: Policy) -> list[Finding]:
    out, done = [], set()
    for d in deps:
        if (d.file, d.name) in done:
            continue
        done.add((d.file, d.name))
        # 오프라인 도구이므로 누락은 안전 판정이 아니라 정책 자료가 없다는 별도 결과다.
        lic = policy.licenses.get(d.name)
        if lic is None:
            out.append(Finding("DA006", "LOW", d.raw_name, d.file, d.line,
                               "정책 파일에 라이선스 정보가 없어 검사하지 못했습니다", d.spec))
        elif lic.lower() in policy.denied:
            out.append(Finding("DA006", "HIGH", d.raw_name, d.file, d.line,
                               f"금지된 라이선스: {lic}", d.spec))
        elif policy.allowed and lic.lower() not in policy.allowed:
            out.append(Finding("DA006", "MEDIUM", d.raw_name, d.file, d.line,
                               f"허용 목록에 없는 라이선스: {lic}", d.spec))
    return out
