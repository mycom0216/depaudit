# DepAudit

`requirements.txt`와 `package.json`을 **네트워크 없이** 점검하는 CLI. Python 표준 라이브러리만 사용합니다.

## 실행
```powershell
$env:PYTHONPATH = "src"
python -m depaudit check samples/set3/requirements.txt --policy samples/policy.json
python -m depaudit check samples/set2/package.json --format json --fail-on high
python -I -m unittest discover -s tests
```
종료 코드: 0 정상, 1 `--fail-on` 기준 이상 발견, 2 입력 오류.

## 규칙
| 규칙 | 내용 |
|---|---|
| DA001 | 버전 미고정 (`>=`, `*`, `latest`, 버전 없음 등) |
| DA002 | 같은 파일 내 중복 선언 |
| DA003 | 와일드카드 버전 (`==2.*`, `18.x`) |
| DA004 | git/URL/로컬 경로 의존성 |
| DA005 | 개발/운영 혼재 |
| DA006 | 라이선스 정책 위반 (`--policy` 지정 시) |

정책 JSON 형식은 `samples/policy.json`과 [명세서](docs/02_요구사항명세서.md)를 참고하세요. 샘플의 패키지와 라이선스는 설명용 가상 데이터입니다.

## 한계
lock 파일·전이 의존성·poetry/yarn은 지원하지 않으며, pip의 개발/운영 구분은 파일명에 의존합니다. 자세한 내용은 [포트폴리오](docs/04_포트폴리오.md)에 있습니다.

## 문서
[요구사항 분석서](docs/01_요구사항분석서.md) · [요구사항 명세서](docs/02_요구사항명세서.md) · [개발 일정표](docs/03_개발일정표.md) · [포트폴리오](docs/04_포트폴리오.md) · [순서도](docs/05_순서도.md) · [데이터 정의서](docs/06_데이터정의서.md)
