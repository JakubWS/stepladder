#!/usr/bin/env python3
"""Stack matrix: for every stack whose toolchain is installed, build a 2-test mini project and check that
`flow check` reports PASS (green), FAIL (one wrong expectation) and FAIL (no tests at all).

    python selftest/stack_matrix.py [stack ...]

Verifies the result parsers (junit/regex/go_json) against REAL tool output. Stacks whose tools are missing are
skipped, not failed. Gradle/Maven/dotnet need network access for dependencies on the first run.
NOTE: fixtures were written from memory and have not been executed yet (see todo.md); a failing row can be a
fixture problem, not a toolkit problem - read the printed output of that row first.
"""
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from helpers import TEMPLATE, flow, sh  # noqa: E402

JAVA_MAIN = "public class Calc { public static int add(int a, int b) { return a + b; } }\n"
JAVA_TEST = ("import org.junit.jupiter.api.Test;\nimport static org.junit.jupiter.api.Assertions.assertEquals;\n"
             "class CalcTest {\n  @Test void adds() { assertEquals(@@V@@, Calc.add(2, 2)); }\n"
             "  @Test void zero() { assertEquals(0, Calc.add(0, 0)); }\n}\n")
C_TEST = ('#include <stdio.h>\n#include "../calc.h"\nint main(void) {\n    int failed = 0;\n'
          '    if (add(2, 2) != @@V@@) failed++;\n    if (add(0, 0) != 0) failed++;\n'
          '    printf("TESTS: 2 FAILED: %d\\n", failed);\n    return failed ? 1 : 0;\n}\n')
PY_CALC = "def add(a, b):\n    return a + b\n"

FIXTURES = {
    "python": {"need": ["python", "pytest"], "tests": ["tests/test_calc.py"], "files": {
        "src/__init__.py": "", "tests/__init__.py": "", "src/calc.py": PY_CALC,
        "tests/test_calc.py": "from src.calc import add\n\n\ndef test_add():\n    assert add(2, 2) == @@V@@\n\n\ndef test_zero():\n    assert add(0, 0) == 0\n"}},
    "python-unittest": {"need": ["python"], "tests": ["tests/test_calc.py"], "files": {
        "src/__init__.py": "", "tests/__init__.py": "", "src/calc.py": PY_CALC,
        "tests/test_calc.py": "import unittest\n\nfrom src.calc import add\n\n\nclass T(unittest.TestCase):\n    def test_add(self):\n        self.assertEqual(@@V@@, add(2, 2))\n\n    def test_zero(self):\n        self.assertEqual(0, add(0, 0))\n"}},
    "node": {"need": ["node"], "tests": ["test/calc.test.js"], "files": {
        "package.json": '{"name": "fx", "version": "1.0.0"}\n', "src/calc.js": "exports.add = (a, b) => a + b;\n",
        "test/calc.test.js": "const test = require('node:test');\nconst assert = require('node:assert/strict');\nconst { add } = require('../src/calc');\ntest('add', () => { assert.equal(add(2, 2), @@V@@); });\ntest('zero', () => { assert.equal(add(0, 0), 0); });\n"}},
    "go": {"need": ["go"], "tests": ["calc_test.go"], "files": {
        "go.mod": "module fx\n\ngo 1.20\n", "calc.go": "package fx\n\nfunc Add(a, b int) int { return a + b }\n",
        "calc_test.go": 'package fx\n\nimport "testing"\n\nfunc TestAdd(t *testing.T) {\n\tif Add(2, 2) != @@V@@ {\n\t\tt.Fatal("bad")\n\t}\n}\n\nfunc TestZero(t *testing.T) {\n\tif Add(0, 0) != 0 {\n\t\tt.Fatal("bad")\n\t}\n}\n'}},
    "rust": {"need": ["cargo"], "tests": ["tests/calc.rs"], "files": {
        "Cargo.toml": '[package]\nname = "fx"\nversion = "0.1.0"\nedition = "2021"\n', "src/lib.rs": "pub fn add(a: i32, b: i32) -> i32 { a + b }\n",
        "tests/calc.rs": "use fx::add;\n\n#[test]\nfn adds() { assert_eq!(add(2, 2), @@V@@); }\n\n#[test]\nfn zero() { assert_eq!(add(0, 0), 0); }\n"}},
    "c-make": {"need": ["make", "cc"], "tests": ["tests/test_calc.c"], "files": {
        "Makefile": "test:\n\t$(CC) -o tests/run tests/test_calc.c calc.c && ./tests/run\n", "calc.h": "int add(int a, int b);\n",
        "calc.c": '#include "calc.h"\nint add(int a, int b) { return a + b; }\n', "tests/test_calc.c": C_TEST}},
    "c": {"need": ["cmake", "ctest"], "tests": ["tests/test_calc.c"], "files": {
        "CMakeLists.txt": "cmake_minimum_required(VERSION 3.10)\nproject(fx C)\nenable_testing()\nadd_library(calc calc.c)\nadd_executable(t tests/test_calc.c)\ntarget_link_libraries(t calc)\nadd_test(NAME calc COMMAND t)\n",
        "calc.h": "int add(int a, int b);\n", "calc.c": '#include "calc.h"\nint add(int a, int b) { return a + b; }\n', "tests/test_calc.c": C_TEST}},
    "dotnet": {"need": ["dotnet"], "tests": ["CalcTests.cs"], "files": {
        "Fx.csproj": '<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup><TargetFramework>@@TFM@@</TargetFramework><IsPackable>false</IsPackable></PropertyGroup><ItemGroup><PackageReference Include="Microsoft.NET.Test.Sdk" Version="17.9.0" /><PackageReference Include="xunit" Version="2.7.0" /><PackageReference Include="xunit.runner.visualstudio" Version="2.5.7" /></ItemGroup></Project>\n',
        "CalcTests.cs": "using Xunit;\npublic class CalcTests {\n  static int Add(int a, int b) => a + b;\n  [Fact] public void Adds() { Assert.Equal(@@V@@, Add(2, 2)); }\n  [Fact] public void Zero() { Assert.Equal(0, Add(0, 0)); }\n}\n"}},
    "gradle": {"need": ["gradle", "java"], "tests": ["src/test/java/CalcTest.java"], "files": {
        "settings.gradle": "rootProject.name = 'fx'\n",
        "build.gradle": "plugins { id 'java' }\nrepositories { mavenCentral() }\ndependencies {\n  testImplementation 'org.junit.jupiter:junit-jupiter:5.10.2'\n  testRuntimeOnly 'org.junit.platform:junit-platform-launcher'\n}\ntest { useJUnitPlatform() }\n",
        "src/main/java/Calc.java": JAVA_MAIN, "src/test/java/CalcTest.java": JAVA_TEST}},
    "maven": {"need": ["mvn", "java"], "tests": ["src/test/java/CalcTest.java"], "files": {
        "pom.xml": '<project xmlns="http://maven.apache.org/POM/4.0.0"><modelVersion>4.0.0</modelVersion><groupId>fx</groupId><artifactId>fx</artifactId><version>1</version><properties><maven.compiler.source>17</maven.compiler.source><maven.compiler.target>17</maven.compiler.target><project.build.sourceEncoding>UTF-8</project.build.sourceEncoding></properties><dependencies><dependency><groupId>org.junit.jupiter</groupId><artifactId>junit-jupiter</artifactId><version>5.10.2</version><scope>test</scope></dependency></dependencies><build><plugins><plugin><artifactId>maven-surefire-plugin</artifactId><version>3.2.5</version></plugin></plugins></build></project>\n',
        "src/main/java/Calc.java": JAVA_MAIN, "src/test/java/CalcTest.java": JAVA_TEST}},
}


def have(tool):
    if tool == "pytest":
        return subprocess.run([sys.executable, "-c", "import pytest"], capture_output=True).returncode == 0
    if tool == "python":
        return True
    return shutil.which(tool) is not None


def dotnet_tfm():
    try:
        major = subprocess.run(["dotnet", "--version"], capture_output=True, text=True).stdout.split(".")[0]
        return f"net{int(major)}.0"
    except (OSError, ValueError):
        return "net8.0"


def build(stack, variant):
    fx = FIXTURES[stack]
    d = Path(tempfile.mkdtemp(prefix=f"matrix_{stack}_"))
    r = sh([sys.executable, str(TEMPLATE / "install.py"), str(d), "--stack", stack, "--project", "fx"], TEMPLATE)
    if r.returncode != 0:
        raise RuntimeError(r.stdout + r.stderr)
    value = "5" if variant == "red" else "4"
    for rel, text in fx["files"].items():
        if variant == "empty" and rel in fx["tests"]:
            continue
        p = d / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text.replace("@@V@@", value).replace("@@TFM@@", dotnet_tfm()), encoding="utf-8")
    return d


def run_stack(stack):
    rows = []
    for variant, want_pass in (("green", True), ("red", False), ("empty", False)):
        d = build(stack, variant)
        r = flow(d, "check")
        passed = r.returncode == 0 and "RESULT: PASS" in r.stdout
        failed = r.returncode == 1 and "RESULT: FAIL" in r.stdout
        ok = passed if want_pass else failed
        last = (r.stdout.strip().splitlines() or ["(no output)"])[-1]
        rows.append((variant, ok, last, r.stdout[-700:] if not ok else ""))
    return rows


def main():
    wanted = sys.argv[1:] or sorted(FIXTURES)
    bad = 0
    for stack in wanted:
        if stack not in FIXTURES:
            print(f"?    {stack}: no fixture")
            continue
        missing = [t for t in FIXTURES[stack]["need"] if not have(t)]
        if missing:
            print(f"SKIP {stack}: missing {', '.join(missing)}")
            continue
        for variant, ok, last, dump in run_stack(stack):
            print(f"{'OK  ' if ok else 'FAIL'} {stack:<16} {variant:<6} {last}")
            if not ok:
                bad += 1
                print("     --- output tail ---\n" + dump)
    print(f"MATRIX: {'FAIL' if bad else 'OK'} problems={bad}")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
