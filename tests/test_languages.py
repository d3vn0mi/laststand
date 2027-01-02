"""Which files are source, which are tests, and which source files have a test. All of that goes by names, and each
language has its own habits."""
from pathlib import Path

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
    ("src/testimonials.js", "tests/testimonials.js"),
])
def test_a_test_can_spell_the_name_in_another_way(tmp_path, source, test):
    for name in (source, test, "src/other.go"):
        write(tmp_path, name, "line\n" * 60)
    assert untested(tmp_path) == {"src/other.go"}


def test_a_page_of_an_app_for_the_tests_says_nothing_about_all_others(tmp_path):
    """In SvelteKit each of them is called +page.svelte."""
    for name in ("tests/app/routes/+page.svelte", "src/routes/cart/+page.svelte", "src/routes/cart/+page.server.ts"):
        write(tmp_path, name, "line\n" * 60)
    assert untested(tmp_path) == {"src/routes/cart/+page.svelte", "src/routes/cart/+page.server.ts"}


# A source file, and what its tests are usually called. Whoever adds an ending to `code` adds a line here.
USUAL = [
    ("shop/cart.py", "tests/test_cart.py"),
    ("src/cart.js", "src/cart.test.js"), ("src/cart.mjs", "test/cart.test.mjs"), ("src/cart.cjs", "test/cart.test.cjs"),
    ("src/Cart.jsx", "src/__tests__/Cart.jsx"), ("src/Cart.tsx", "src/Cart.test.tsx"),
    ("src/cart.ts", "src/cart.spec.ts"), ("src/cart.mts", "src/cart.spec.mts"), ("src/cart.cts", "src/cart.spec.cts"),
    ("src/Cart.vue", "src/Cart.spec.ts"), ("src/ShopCart.vue", "tests/unit/shop-cart.spec.js"),
    ("src/lib/Cart.svelte", "src/lib/Cart.svelte.test.ts"), ("src/components/Cart.astro", "test/Cart.test.ts"),
    ("cart.go", "cart_test.go"), ("src/cart.rs", "tests/cart.rs"), ("src/cart.zig", "test/cart.zig"),
    ("src/cart.c", "tests/test_cart.c"), ("src/cart.cc", "src/cart_test.cc"), ("src/cart.cpp", "tests/CartTest.cpp"),
    ("src/cart.cxx", "tests/cart_test.cxx"), ("include/cart.h", "tests/cart_test.cc"),
    ("include/cart.hh", "tests/cart_test.cc"), ("include/cart.hpp", "tests/cart_test.cpp"),
    ("include/cart.hxx", "tests/cart_test.cxx"),
    ("Shop/Cart.m", "ShopTests/CartTests.m"), ("Shop/Cart.mm", "ShopTests/CartTests.mm"),
    ("cart.m", "tests/testCart.m"),  # MATLAB
    ("Sources/Shop/Cart.swift", "Tests/ShopTests/CartTests.swift"),
    ("Shop/Cart.cs", "Shop.Tests/CartTests.cs"), ("src/Shop/Cart.fs", "tests/Shop.Tests/CartTests.fs"),
    ("src/main/java/Cart.java", "src/test/java/CartTest.java"),
    ("src/main/kotlin/Cart.kt", "src/test/kotlin/CartTest.kt"),
    ("src/main/scala/Cart.scala", "src/test/scala/CartSpec.scala"),
    ("src/main/groovy/Cart.groovy", "src/test/groovy/CartSpec.groovy"),
    ("src/shop/cart.clj", "test/shop/cart_test.clj"), ("src/shop/cart.cljs", "test/shop/cart_test.cljs"),
    ("src/shop/cart.cljc", "test/shop/cart_test.cljc"),
    ("lib/cart.dart", "test/cart_test.dart"), ("lib/cart.rb", "spec/cart_spec.rb"),
    ("src/Cart.php", "tests/CartTest.php"),
    ("lib/Shop/Cart.pm", "t/shop-cart.t"), ("bin/cart.pl", "t/cart.t"), ("src/cart.lua", "spec/cart_spec.lua"),
    ("R/cart.R", "tests/testthat/test-cart.R"), ("src/cart.jl", "test/test_cart.jl"),
    ("lib/shop/cart.ex", "test/shop/cart_test.exs"), ("src/cart.erl", "test/cart_SUITE.erl"),
    ("src/cart.gleam", "test/cart_test.gleam"), ("src/Shop/Cart.hs", "test/Shop/CartSpec.hs"),
    ("lib/cart.ml", "test/test_cart.ml"), ("src/Cart.sol", "test/Cart.t.sol"),
    ("bin/cart.sh", "test/cart.bats"), ("lib/cart.bash", "test/cart.bats"), ("cart.zsh", "tests/cart.zsh"),
    ("cart.ksh", "tests/cart.ksh"),
    ("Cart.ps1", "Cart.Tests.ps1"), ("Shop.psm1", "tests/Shop.Tests.ps1"),
]


@pytest.mark.parametrize("source, test", USUAL)
def test_a_file_with_its_usual_test_needs_no_other(tmp_path, source, test):
    other = str(Path(source).with_name(f"basket{Path(source).suffix}").as_posix())
    for name in (source, test, other):
        write(tmp_path, name, "line\n" * 60)
    assert {f.path: f.is_test for f in scan(tmp_path).files} == {source: False, test: True, other: False}
    assert untested(tmp_path) == {other}


def test_each_language_is_tried():
    tried = {Path(name).suffix.lower() for pair in USUAL for name in pair}
    assert laststand.CODE_EXT <= tried


def test_scripts_of_elixir_are_no_source(tmp_path):
    """They set up the project, or move a database from one version to the next. Only the tests are .exs files, too."""
    for name in ("lib/cart.ex", "mix.exs", "config/config.exs", "priv/repo/migrations/1_carts.exs", "test/helper.exs"):
        write(tmp_path, name, "# TODO: line\n" * 60)
    assert {f.path: f.is_test for f in scan(tmp_path).files} == {"lib/cart.ex": False, "test/helper.exs": True}


@pytest.mark.parametrize("ending, tested, other", [
    (".rs", "#[cfg(test)]\nmod tests;\n", "// #[cfg(test)]\n"),  # they are in a file of their own, called tests.rs
    (".zig", 'test "adds a line" {\n    try expect(true);\n}\n', 'const text = "test {";\n// test {\n'),
    (".zig", "test {\n}\n", "pub fn test_price() void {\n}\n"),
    (".zig", "    test add {\n    }\n", "const latest = struct {\n};\n"),
    (".erl", "add_test() ->\n    ok.\n", "-ifdef(TEST).\n-export([add/1]).\n-endif.\n"),
    (".erl", "add_test_() ->\n    [fun add/0].\n", "run() ->\n    add_test().\nadd_test(X) ->\n    X.\n"),
])
def test_tests_can_be_in_the_source_file(tmp_path, ending, tested, other):
    write(tmp_path, f"src/cart{ending}", "// line\n" * 60 + tested)
    write(tmp_path, f"src/basket{ending}", "// line\n" * 60 + other)
    assert untested(tmp_path) == {f"src/basket{ending}"}


@pytest.mark.parametrize("name", [
    "setup.py", "noxfile.py", "docs/conf.py", "docs/source/conf.py", "build.zig", "examples/one/build.zig",
    "project.clj", "build.clj", "Package.swift", "Makefile.PL", "web/vite.config.ts", "eslint.config.mjs",
    "karma.conf.js", ".eslintrc.cjs", "gulpfile.js", "web/Gruntfile.js", "src/types.d.ts", "src/env.d.mts",
])
def test_nobody_writes_tests_for_what_sets_up_the_tools_or_declares_types(tmp_path, name):
    for file in (name, "src/cart.ts"):
        write(tmp_path, file, "line\n" * 60)
    assert untested(tmp_path) == {"src/cart.ts"}
    assert name in {t.file for t in build_tasks(scan(tmp_path)) if t.kind == "bughunt"}  # there can be bugs in there


@pytest.mark.parametrize("name", [
    "src/config.ts", "src/app_config.py", "src/build.py", "src/setup.ts", "src/model.d.py",
    "shop/setup.py", "shop/conf.py", "src/shop/project.clj", "src/shop/build.clj", "lib/std/Build.zig",
])
def test_a_name_that_only_looks_like_that_says_nothing(tmp_path, name):
    write(tmp_path, name, "line\n" * 60)
    assert untested(tmp_path) == {name}


def test_what_renv_has_written_is_not_source_of_the_project(tmp_path):
    """Each project that uses it has a copy of this script, with more than a thousand lines."""
    for name in ("renv/activate.R", "R/cart.R"):
        write(tmp_path, name, "line\n" * 60)
    assert [f.path for f in scan(tmp_path).files] == ["R/cart.R"]
