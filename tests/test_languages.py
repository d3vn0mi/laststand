"""Which files are source, which are tests, and which source files have a test. All of that goes by names, and each
language has its own habits."""
import pytest

import laststand
from conftest import write
from laststand import build_tasks, scan


def untested(root) -> set:
    """The files that laststand offers to write tests for."""
    return {t.file for t in build_tasks(scan(root), per_kind=1000) if t.kind == "tests"}


@pytest.mark.parametrize("path, expected", [
    ("src/Cart.Tests.ps1", True), ("cart-tests.js", True), ("src/cart.test-d.ts", True), ("src/cart.spec-d.mts", True),
    ("lib/cart.t", True), ("ci/cart.bats", True), ("t/Util.pm", True), ("t/lib/Shop.pm", True), ("tst/Cart.ps1", True),
    ("src/cart.ts", False), ("src/product-specs.ts", False), ("src/contests.py", False), ("src/t.py", False),
    ("app/t/[topic]/page.tsx", False),  # a route of a web application
])
def test_what_a_test_file_is_called(path, expected):
    assert laststand.is_test_path(path) is expected


@pytest.mark.parametrize("source, test", [
    ("src/NamesAndValues.ts", "e2e/names-and-values.test.ts"), ("src/names-and-values.js", "test/namesAndValues.js"),
    ("lib/user_agent.rb", "spec/UserAgentSpec.rb"), ("src/priorityqueue.py", "tests/test_priority_queue.py"),
    ("src/IndexWriter.java", "src/test/java/TestIndexWriter.java"), ("src/cart.ts", "types/cart.test-d.ts"),
    ("src/menu.svelte.ts", "tests/menu.test.ts"), ("src/menu.svelte.ts", "src/menu.svelte.test.ts"),
])
def test_a_test_can_spell_the_name_in_another_way(tmp_path, source, test):
    for name in (source, test, "src/other.go"):
        write(tmp_path, name, "line\n" * 60)
    assert untested(tmp_path) == {"src/other.go"}
