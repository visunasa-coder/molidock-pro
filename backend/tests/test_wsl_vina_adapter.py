from app.services.docking import DockingPipeline


def test_wsl_adapter_translates_only_vina_file_operands():
    command = [
        "wsl.exe", "-e", "/mnt/c/tools/vina", "--receptor",
        r"C:\\Users\\tester\\work dir\\receptor.pdbqt", "--ligand",
        r"D:\\scratch\\ligand.pdbqt", "--seed", "123", "--out",
        r"C:\\Users\\tester\\work dir\\pose.pdbqt",
    ]

    adapted = DockingPipeline._adapt_wsl_file_arguments(command)

    assert adapted == [
        "wsl.exe", "-e", "/mnt/c/tools/vina", "--receptor",
        "/mnt/c/Users/tester/work dir/receptor.pdbqt", "--ligand",
        "/mnt/d/scratch/ligand.pdbqt", "--seed", "123", "--out",
        "/mnt/c/Users/tester/work dir/pose.pdbqt",
    ]
    assert command[4].startswith("C:")


def test_wsl_adapter_leaves_native_engine_and_relative_paths_unchanged():
    assert DockingPipeline._adapt_wsl_file_arguments(
        ["vina", "--receptor", "relative.pdbqt", "--out", "pose.pdbqt"]
    ) == ["vina", "--receptor", "relative.pdbqt", "--out", "pose.pdbqt"]
