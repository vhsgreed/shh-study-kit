import os

import unitoolkit


def test_env_file_sets_missing_keys_and_keeps_existing(tmp_path, monkeypatch):
    f = tmp_path / 'env'
    f.write_text('# comment\nUTK_TEST_A=1\nUTK_TEST_B="quoted"\n\nnot a line\nUTK_TEST_C=from-file\n')
    monkeypatch.setenv('UNITOOLKIT_ENV_FILE', str(f))
    monkeypatch.setenv('UTK_TEST_C', 'from-env')
    for k in ('UTK_TEST_A', 'UTK_TEST_B'):
        monkeypatch.delenv(k, raising=False)
    unitoolkit._load_env_file()
    assert os.environ['UTK_TEST_A'] == '1'
    assert os.environ['UTK_TEST_B'] == 'quoted'
    assert os.environ['UTK_TEST_C'] == 'from-env'      # the environment wins


def test_empty_path_reads_nothing(monkeypatch):
    monkeypatch.setenv('UNITOOLKIT_ENV_FILE', '')
    monkeypatch.delenv('UTK_TEST_A', raising=False)
    unitoolkit._load_env_file()
    assert 'UTK_TEST_A' not in os.environ
