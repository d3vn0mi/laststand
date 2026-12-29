"""Several repositories in one call: what they share, and what each has for itself."""
import laststand
from laststand import build_tasks, scan

from conftest import sh, write


def settle(root, **typed):
    """Read the settings for this repository, as a call does before anything else."""
    return laststand.settings({"cmd": "scan", **typed}, root, ask=lambda text: True)


def a_repo(tmp_path, name, **files):
    """A repository with these files, and one source file that is worth a job."""
    root = tmp_path / name
    for path, text in {"src/app.py": "x = 1\n" * 60 + "# TODO: one\n", **files}.items():
        write(root, path, text)
    sh(root, "init", "-q", "-b", "main")
    sh(root, "add", "-A")
    sh(root, "commit", "-q", "-m", "init")
    return root


def test_what_belongs_to_one_repository_can_be_put_aside_and_back(tmp_path):
    vue = a_repo(tmp_path, "vue", **{"laststand.toml": '[settings]\ncode = [".blade"]\n[job.docstrings]\n'
                                                       'prompt = "Write them."\n', "src/view.blade": "x\n" * 60})
    plain = a_repo(tmp_path, "plain", **{"src/view.blade": "x\n" * 60})
    settle(vue)
    of_vue = laststand.tables()
    settle(plain)
    of_plain = laststand.tables()
    assert "docstrings" not in laststand.KINDS and ".blade" not in laststand.CODE_EXT
    assert not any(f.path.endswith(".blade") for f in scan(plain).files)

    laststand.put_back(of_vue)
    assert "docstrings" in laststand.KINDS and ".blade" in laststand.CODE_EXT
    assert any(f.path.endswith(".blade") for f in scan(vue).files)
    assert any(t.kind == "docstrings" for t in build_tasks(scan(vue)))

    laststand.put_back(of_plain)
    assert "docstrings" not in laststand.KINDS and ".blade" not in laststand.CODE_EXT
    assert not any(t.kind == "docstrings" for t in build_tasks(scan(plain)))


def test_what_is_put_aside_does_not_change_with_the_tables(tmp_path):
    settle(a_repo(tmp_path, "one"))
    kept = laststand.tables()
    laststand.KINDS["mine"] = laststand.Kind(prompt="x")
    laststand.MODELS["mine"] = {"price": 1.0, "quality": 1.0}
    laststand.MODES["mine"] = {}
    laststand.CODE_EXT.add(".mine")
    for _ in range(2):  # it can be put back as often as need be
        laststand.put_back(kept)
        assert not any("mine" in str(name) for table in (laststand.KINDS, laststand.MODELS, laststand.MODES,
                                                         laststand.CODE_EXT) for name in table)
        laststand.CODE_EXT.add(".mine")
