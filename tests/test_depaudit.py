import contextlib
import io
import json
import re
import socket
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from depaudit.cli import main
from depaudit.parser import ParseError, parse_file, parse_package_json, parse_requirements
from depaudit.rules import Policy, check

S = ROOT / "samples"
POLICY = S / "policy.json"
SET1 = [str(S / "set1" / "requirements.txt"), str(S / "set1" / "requirements-dev.txt")]
SET2 = [str(S / "set2" / "package.json")]
SET3 = [str(S / "set3" / "requirements.txt")]


def run_cli(*argv):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = main(list(argv))
    return code, out.getvalue(), err.getvalue()


def rules_of(findings, rule):
    return [f for f in findings if f.rule == rule]


def counts(findings):
    c = {"HIGH": 0, "MEDIUM": 0, "LOW": 0}
    for f in findings:
        c[f.severity] += 1
    return c


# 서로 다른 두 생태계의 입력을 공통 모델로 변환하고 파일/행 단서를 보존하는지 점검한다.
class TestParser(unittest.TestCase):
    def test_pip_basic_and_normalization(self):
        d = parse_requirements("Flask_SQLAlchemy==3.0\n# c\n\nrequests>=2 # x\n")
        self.assertEqual([x.name for x in d], ["flask-sqlalchemy", "requests"])
        self.assertEqual(d[1].spec, ">=2")
        self.assertEqual(d[1].line, 4)

    def test_pip_skips_include_lines_and_options(self):
        d = parse_requirements("-r base.txt\n--index-url https://x.invalid\nflask==1\n")
        self.assertEqual([x.name for x in d], ["flask"])

    def test_pip_vcs_and_url(self):
        d = parse_requirements("git+https://x.invalid/a.git#egg=tool\nmylib @ https://x.invalid/m.tgz\n")
        self.assertTrue(all(x.vcs_or_url for x in d))
        self.assertEqual(d[0].name, "tool")
        self.assertEqual(d[1].name, "mylib")

    def test_pip_extras_and_markers(self):
        d = parse_requirements('uvicorn[standard]==0.27.0 ; python_version >= "3.9"\n')
        self.assertEqual((d[0].name, d[0].spec), ("uvicorn", "==0.27.0"))

    def test_pip_dev_file_name(self):
        self.assertEqual(parse_requirements("a==1", "requirements-dev.txt")[0].kind, "dev")
        self.assertEqual(parse_requirements("a==1", "requirements.txt")[0].kind, "prod")

    def test_pip_garbage_line(self):
        with self.assertRaises(ParseError):
            parse_requirements("???\n")

    def test_npm_sections(self):
        d = parse_package_json(json.dumps({
            "dependencies": {"a": "1.0.0"}, "devDependencies": {"b": "^2"},
            "optionalDependencies": {"c": "3.0.0"}}))
        self.assertEqual({(x.name, x.kind) for x in d},
                         {("a", "prod"), ("b", "dev"), ("c", "prod")})

    def test_npm_url_specs(self):
        d = parse_package_json(json.dumps({"dependencies": {
            "a": "git+https://x.invalid/a.git", "b": "user/repo", "c": "file:../c",
            "d": "^1.0.0", "e": "1.2.3"}}))
        self.assertEqual({x.name: x.vcs_or_url for x in d},
                         {"a": True, "b": True, "c": True, "d": False, "e": False})

    def test_npm_bad_json(self):
        with self.assertRaises(ParseError):
            parse_package_json("{not json")

    def test_missing_file(self):
        with self.assertRaises(ParseError):
            parse_file(str(S / "nope.txt"))


# 파서와 분리한 모델로 규칙의 심각도 및 중복 제거를 점검한다.
class TestRules(unittest.TestCase):
    def pip(self, text, path="requirements.txt", policy=None):
        return check(parse_requirements(text, path), policy)

    def npm(self, obj):
        return check(parse_package_json(json.dumps(obj)))

    def test_pip_pinned_ok(self):
        self.assertEqual(self.pip("flask==3.0.2\n"), [])

    def test_pip_unpinned_levels(self):
        f = {x.name: x.severity for x in self.pip("a\nb>=1\nc~=1.0\nd>1\n")}
        self.assertEqual(f, {"a": "HIGH", "b": "MEDIUM", "c": "LOW", "d": "MEDIUM"})

    def test_pip_wildcard(self):
        f = self.pip("pandas==2.*\n")
        self.assertEqual([x.rule for x in f], ["DA003"])

    def test_npm_levels(self):
        f = {(x.name, x.rule): x.severity for x in self.npm({"dependencies": {
            "a": "*", "b": "latest", "c": "^1.0.0", "d": ">=1.0.0", "e": "1.2.3", "f": "18.x"}})}
        self.assertEqual(f, {("a", "DA001"): "HIGH", ("b", "DA001"): "HIGH",
                             ("c", "DA001"): "LOW", ("d", "DA001"): "MEDIUM",
                             ("f", "DA003"): "MEDIUM"})

    def test_vcs_high_and_no_double_report(self):
        f = self.pip("mylib @ https://x.invalid/m.tgz\n")
        self.assertEqual([(x.rule, x.severity) for x in f], [("DA004", "HIGH")])

    def test_duplicate_case_insensitive(self):
        f = rules_of(self.pip("requests==1\nRequests==2\n"), "DA002")
        self.assertEqual(len(f), 1)
        self.assertEqual(f[0].line, 2)

    def test_same_name_in_two_files_is_not_duplicate(self):
        deps = (parse_requirements("a==1\n", "requirements.txt")
                + parse_requirements("a==1\n", "requirements-dev.txt"))
        self.assertEqual(rules_of(check(deps), "DA002"), [])

    def test_prod_dev_conflict(self):
        f = rules_of(self.npm({"dependencies": {"x": "1.0.0"}, "devDependencies": {"x": "1.0.0"}}), "DA005")
        self.assertEqual([x.severity for x in f], ["MEDIUM"])

    def test_dev_tool_in_prod(self):
        f = rules_of(self.pip("pytest==8.0.0\n"), "DA005")
        self.assertEqual([x.severity for x in f], ["LOW"])
        self.assertEqual(self.pip("pytest==8.0.0\n", "requirements-dev.txt"), [])

    def test_license_rules(self):
        pol = Policy.from_json(json.dumps({
            "allowed": ["MIT"], "denied": ["AGPL-3.0"],
            "licenses": {"a": "AGPL-3.0", "b": "GPL-2.0", "c": "MIT"}}))
        f = {x.name: x.severity for x in rules_of(self.pip("a==1\nb==1\nc==1\nd==1\n", policy=pol), "DA006")}
        self.assertEqual(f, {"a": "HIGH", "b": "MEDIUM", "d": "LOW"})

    def test_no_policy_no_license_findings(self):
        self.assertEqual(rules_of(self.pip("a==1\n"), "DA006"), [])

    def test_policy_validation(self):
        with self.assertRaises(ValueError):
            Policy.from_json("[]")
        with self.assertRaises(ValueError):
            Policy.from_json('{"licenses": []}')

    def test_sorted_by_severity(self):
        f = self.pip("a\nb~=1\nc>=1\n")
        self.assertEqual([x.severity for x in f], ["HIGH", "MEDIUM", "LOW"])


class TestSamples(unittest.TestCase):
    def deps(self, files):
        return [d for f in files for d in parse_file(f)]

    def policy(self):
        return Policy.from_json(POLICY.read_text(encoding="utf-8"))

    def test_set1_clean(self):
        self.assertEqual(check(self.deps(SET1), self.policy()), [])

    def test_set2_counts(self):
        self.assertEqual(counts(check(self.deps(SET2), self.policy())),
                         {"HIGH": 3, "MEDIUM": 3, "LOW": 4})

    def test_set3_counts(self):
        f = check(self.deps(SET3), self.policy())
        self.assertEqual(counts(f), {"HIGH": 4, "MEDIUM": 4, "LOW": 4})
        self.assertIn("copyleft-lib", [x.name for x in rules_of(f, "DA006") if x.severity == "HIGH"])


# CLI 소비자가 사용하는 종료 코드(정상, 정책 위반, 입력 오류)와 리포트 계약을 확인한다.
class TestCli(unittest.TestCase):
    def test_exit_0_without_fail_on(self):
        self.assertEqual(run_cli("check", *SET3)[0], 0)

    def test_fail_on_levels(self):
        self.assertEqual(run_cli("check", *SET3, "--fail-on", "high")[0], 1)
        self.assertEqual(run_cli("check", *SET1, "--policy", str(POLICY), "--fail-on", "low")[0], 0)

    def test_fail_on_threshold(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "requirements.txt"
            p.write_text("a~=1.0\n", encoding="utf-8")
            self.assertEqual(run_cli("check", str(p), "--fail-on", "medium")[0], 0)
            self.assertEqual(run_cli("check", str(p), "--fail-on", "low")[0], 1)

    def test_exit_2_missing_file(self):
        code, _, err = run_cli("check", str(S / "nope.txt"))
        self.assertEqual(code, 2)
        self.assertIn("오류", err)

    def test_exit_2_bad_policy(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "p.json"
            p.write_text("{bad", encoding="utf-8")
            self.assertEqual(run_cli("check", *SET1, "--policy", str(p))[0], 2)

    def test_json_output(self):
        code, out, _ = run_cli("check", *SET2, "--policy", str(POLICY), "--format", "json")
        data = json.loads(out)
        self.assertEqual(data["dependencies"], 9)
        self.assertEqual(data["summary"], {"HIGH": 3, "MEDIUM": 3, "LOW": 4})
        self.assertEqual(len(data["findings"]), 10)

    def test_markdown_output(self):
        _, out, _ = run_cli("check", *SET3, "--policy", str(POLICY))
        self.assertIn("| HIGH | DA006 | copyleft-lib |", out)


# 네트워크가 차단된 조건에서도 입력 파일만으로 판단할 수 있어야 한다.
class TestOffline(unittest.TestCase):
    """NFR-01: 네트워크 호출 없음."""

    def test_runs_with_sockets_disabled(self):
        def boom(*a, **k):
            raise AssertionError("네트워크 접근 시도")
        with mock.patch.object(socket, "socket", boom), \
             mock.patch.object(socket, "create_connection", boom), \
             mock.patch.object(socket, "getaddrinfo", boom):
            for files in (SET1, SET2, SET3):
                code, _, _ = run_cli("check", *files, "--policy", str(POLICY), "--format", "json")
                self.assertEqual(code, 0)

    def test_source_has_no_network_imports(self):
        banned = re.compile(r"^\s*(import|from)\s+(socket|ssl|urllib|http|requests|httpx|aiohttp|ftplib|smtplib)\b", re.M)
        for p in (ROOT / "src" / "depaudit").glob("*.py"):
            self.assertIsNone(banned.search(p.read_text(encoding="utf-8")), p.name)


if __name__ == "__main__":
    unittest.main()
