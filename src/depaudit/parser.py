"""requirements.txt / package.json 파서. 네트워크·파일 외 I/O 없음."""
from __future__ import annotations
import json
import re
from dataclasses import dataclass
from pathlib import PurePath


class ParseError(ValueError):
    pass


@dataclass(frozen=True)
class Dep:
    name: str          # 정규화된 이름 (pip: 소문자, -/_/. 통일)
    raw_name: str      # 원문 이름
    spec: str          # 버전 지정자 원문 ("" = 없음)
    kind: str          # "prod" | "dev"
    ecosystem: str     # "pip" | "npm"
    file: str
    line: int          # npm은 0 (줄 번호 없음)
    vcs_or_url: bool = False


_REQ = re.compile(r"^\s*([A-Za-z0-9][A-Za-z0-9._-]*)\s*(\[[^\]]*\])?\s*(.*)$")


# pip에서 점·밑줄·하이픈 표기가 달라져도 같은 패키지로 비교한다. 원문 이름은 신고 위치를 읽기 쉽도록 따로 보존한다.
def normalize_pip(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


# 파일 내용에 개발/운영 메타데이터가 없으므로 이름에 근거한 휴리스틱이다.
def _is_dev_file(path: str) -> bool:
    stem = PurePath(path).stem.lower()
    return any(t in stem for t in ("dev", "test", "lint", "ci"))


def parse_requirements(text: str, path: str = "requirements.txt") -> list[Dep]:
    kind = "dev" if _is_dev_file(path) else "prod"
    deps: list[Dep] = []
    for n, raw in enumerate(text.splitlines(), 1):
        line = raw.split(" #", 1)[0].strip()
        if not line or line.startswith("#") or line.startswith("-r") or line.startswith("--"):
            continue
        # 직접 참조는 버전 식의 문법으로 해석하지 않고 출처 종류를 별도 플래그로 넘긴다.
        if line.startswith(("git+", "http://", "https://", "svn+", "hg+")) or " @ " in line:
            m = re.search(r"#egg=([A-Za-z0-9._-]+)", line)
            name = m.group(1) if m else (line.split(" @ ")[0].strip() if " @ " in line else line)
            deps.append(Dep(normalize_pip(name), name, line, kind, "pip", path, n, True))
            continue
        m = _REQ.match(line)
        if not m:
            raise ParseError(f"{path}:{n}: 해석할 수 없는 줄: {line!r}")
        # extras와 환경 마커는 설치 조건이지만 버전 고정 판정에는 사용하지 않는다.
        name, _, spec = m.group(1), m.group(2), m.group(3).split(";", 1)[0].strip()
        deps.append(Dep(normalize_pip(name), name, spec, kind, "pip", path, n))
    return deps


_NPM_SECTIONS = (("dependencies", "prod"), ("optionalDependencies", "prod"),
                 ("devDependencies", "dev"))
_NPM_URL = re.compile(r"^(git\+|git://|github:|gitlab:|bitbucket:|https?://|file:|[\w.-]+/[\w.-]+(#.*)?$)")


def parse_package_json(text: str, path: str = "package.json") -> list[Dep]:
    try:
        data = json.loads(text)
    except json.JSONDecodeError as e:
        raise ParseError(f"{path}: JSON 오류: {e}") from e
    if not isinstance(data, dict):
        raise ParseError(f"{path}: 최상위가 객체가 아닙니다")
    deps: list[Dep] = []
    # npm 매니페스트에 선언된 직접 의존성만 정규화한다. lock 파일이나 전이 의존성은 읽지 않는다.
    for section, kind in _NPM_SECTIONS:
        block = data.get(section) or {}
        if not isinstance(block, dict):
            raise ParseError(f"{path}: {section}가 객체가 아닙니다")
        for name, spec in block.items():
            spec = str(spec).strip()
            deps.append(Dep(name.lower(), name, spec, kind, "npm", path, 0,
                            bool(_NPM_URL.match(spec))))
    return deps


# 파일 형식을 판별해 파서에 넘기는 단계입니다. 지원하지 않는 형식과 지원하지만 비어 있는 목록은 다른 결과가 될 수 있습니다.
# 파서를 추가하면 형식 선택과 선언 위치가 함께 추적되는지 확인하세요.
def parse_file(path: str) -> list[Dep]:
    try:
        with open(path, encoding="utf-8") as f:
            text = f.read()
    except OSError as e:
        raise ParseError(f"{path}: 읽을 수 없습니다 ({e.strerror})") from e
    if PurePath(path).name.lower() == "package.json":
        return parse_package_json(text, path)
    return parse_requirements(text, path)
