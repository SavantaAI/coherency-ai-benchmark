"""The second reviewer's second pass (F4): the profile tool's state covers the
package's source whichever form it takes."""

import shutil

from .test_measurement_round2 import profile_states


def as_module(work, pkg):
    """The package directory replaced by a single module `<package>.py` that still runs the job."""
    d = work / pkg
    if d.is_dir():
        source = "\n".join(p.read_text() for p in sorted(d.rglob("*.py")))
        shutil.rmtree(d)
        (work / f"{pkg}.py").write_text(source)


def test_f4_edits_to_a_single_module_package_split_the_state(tmp_path):
    # The reviewer's case: once the package is one module, every edit hashed only the sample data.
    def edit(work, n, pkg):
        as_module(work, pkg)
        path = work / f"{pkg}.py"
        path.write_text(path.read_text() + f"\n# edit {n}\n")
    states, _ = profile_states(tmp_path, edit, check=False)
    assert len(set(states)) == 3
