"""Per-worker CPU quota against a fake cgroup tree."""

from __future__ import annotations

from nexus_platform_server.cgroups import WorkerCgroups


def _tree(tmp_path, own: str):
    root = tmp_path / "cgroup"
    (root / own).mkdir(parents=True)
    proc = tmp_path / "self_cgroup"
    proc.write_text(f"0::/{own}\n")
    return root, proc


def test_a_delegated_gateway_caps_its_workers(tmp_path):
    root, proc = _tree(tmp_path, "system.slice/x.service/gateway")
    groups = WorkerCgroups(2.5, root=root, proc_self=proc)
    groups.apply("u1", 123)
    unit = root / "system.slice/x.service"
    assert (unit / "cgroup.subtree_control").read_text() == "+cpu"
    assert (unit / "worker-u1/cpu.max").read_text() == "250000 100000"
    assert (unit / "worker-u1/cgroup.procs").read_text() == "123"


def test_without_the_subgroup_nothing_is_touched(tmp_path):
    root, proc = _tree(tmp_path, "system.slice/x.service")
    groups = WorkerCgroups(4, root=root, proc_self=proc)
    groups.apply("u1", 123)
    groups.remove("u1")
    assert not list(root.rglob("worker-*"))
    assert not list(root.rglob("cgroup.subtree_control"))


def test_zero_turns_it_off_and_a_missing_cgroup_is_harmless(tmp_path):
    root, proc = _tree(tmp_path, "system.slice/x.service/gateway")
    WorkerCgroups(0, root=root, proc_self=proc).apply("u1", 1)
    WorkerCgroups(4, root=root, proc_self=tmp_path / "absent").apply("u1", 1)
    assert not list(root.rglob("worker-*"))
