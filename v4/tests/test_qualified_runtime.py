"""Runtime contract tests: metadata only, no model/dependency download."""
import json
from pathlib import Path
import subprocess
import sys
import tomllib

import pytest

from memory_os_v4.ops import qualified_runtime as runtime

ROOT = Path(__file__).resolve().parents[2]


def test_pip_resolution_gate_accepts_lock_and_rejects_actual_failure_shape():
    import importlib.util
    spec = importlib.util.spec_from_file_location('resolution_gate', ROOT / 'scripts/check_runtime_resolution.py')
    gate = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(gate)
    expected = {**runtime.expected_versions(extras=('ops', 'brief')), 'memory-os-ai': '4.0.6'}
    report = {'environment': {'sys_platform': 'darwin', 'platform_machine': 'arm64', 'python_version': '3.11'},
              'install': [{'metadata': {'name': n, 'version': v}} for n, v in expected.items()]}
    assert gate.check(report, '4.0.6')['ok']
    report['install'] = [item for item in report['install'] if item['metadata']['name'] != 'mcp']
    report['install'] += [{'metadata': {'name': 'mcp', 'version': '2.3.0'}},
                          {'metadata': {'name': 'mcp-types', 'version': '2.3.0'}}]
    proof = gate.check(report, '4.0.6')
    assert not proof['ok'] and 'mcp' in proof['mismatches'] and 'mcp-types' in proof['unexpected_packages']
    report['install'].append(report['install'][0])
    assert not gate.check(report, '4.0.6')['ok']


def test_closure_generator_obeys_markers_extras_and_specifiers():
    import importlib.util
    from types import SimpleNamespace
    spec = importlib.util.spec_from_file_location('closure_generator', ROOT / 'scripts/seal_runtime_closure.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    env = {'sys_platform': 'darwin', 'python_version': '3.11'}
    def distribution(name):
        requires = ['b>=1; extra == "crypto"', 'windows; sys_platform == "win32"'] if name == 'a' else []
        return SimpleNamespace(version='1.0', requires=requires, read_text=lambda *a: 'Synthetic METADATA')
    assert set(module.closure(['a[crypto]>=1'], env, distribution)) == {'a', 'b'}
    assert set(module.closure(['a>=1'], env, distribution)) == {'a'}
    with pytest.raises(ValueError, match='does not satisfy'):
        module.closure(['a>=2'], env, distribution)


def test_resolution_gate_attests_exact_wheel_metadata_hash_and_full_plan(tmp_path):
    import hashlib
    import importlib.util
    import zipfile
    spec = importlib.util.spec_from_file_location('resolution_wheel_gate', ROOT / 'scripts/check_runtime_resolution.py')
    gate = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(gate)
    wheel = tmp_path / 'fixture.whl'
    values = runtime.expected_versions(extras=('ops', 'brief'))
    metadata = 'Name: memory-os-ai\nVersion: 4.0.6\n' + ''.join(f'Requires-Dist: {n}=={v}\n' for n, v in values.items())
    with zipfile.ZipFile(wheel, 'w') as archive:
        archive.writestr('memory_os_ai-4.0.6.dist-info/METADATA', metadata)
    report = {'environment': {'sys_platform': 'darwin', 'platform_machine': 'arm64', 'python_version': '3.11'},
              'install': [{'metadata': {'name': n, 'version': v}} for n, v in values.items()]}
    package = {'metadata': {'name': 'memory-os-ai', 'version': '4.0.6'},
               'download_info': {'archive_info': {'hashes': {'sha256': hashlib.sha256(wheel.read_bytes()).hexdigest()}}}}
    report['install'].append(package)
    assert gate.check(report, '4.0.6', wheel=wheel)['ok']
    package['download_info']['archive_info']['hashes']['sha256'] = '0'*64
    assert not gate.check(report, '4.0.6', wheel=wheel)['ok']
    package['download_info']['archive_info']['hashes']['sha256'] = hashlib.sha256(wheel.read_bytes()).hexdigest()
    report['environment']['python_version'] = '3.12'
    assert not gate.check(report, '4.0.6', wheel=wheel)['ok']


@pytest.mark.parametrize('override,minimum', [(None, 5_000_000_000), ('3000000000', 3_000_000_000)])
def test_network_gate_uses_guarded_dry_run_private_home_and_no_credentials(tmp_path, monkeypatch, override, minimum):
    import hashlib
    import importlib.util
    import zipfile
    monkeypatch.syspath_prepend(str(ROOT / 'scripts'))
    monkeypatch.delenv('MEMORY_V4_MIN_FREE_BYTES', raising=False)
    if override is not None:
        monkeypatch.setenv('MEMORY_V4_MIN_FREE_BYTES', override)
    spec = importlib.util.spec_from_file_location('network_gate', ROOT / 'scripts/qualify_runtime_resolution.py')
    gate = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(gate)
    values = runtime.expected_versions(extras=('ops', 'brief'))
    wheel = tmp_path / 'fixture.whl'
    metadata = 'Name: memory-os-ai\nVersion: 4.0.6\n' + ''.join(f'Requires-Dist: {n}=={v}\n' for n, v in values.items())
    with zipfile.ZipFile(wheel, 'w') as archive:
        archive.writestr('memory_os_ai-4.0.6.dist-info/METADATA', metadata)
    (tmp_path / 'pyproject.toml').write_text('[project]\nversion = "4.0.6"\n')
    output = tmp_path / '.local-qualification/resolution'
    report = {'environment': {'sys_platform': 'darwin', 'platform_machine': 'arm64', 'python_version': '3.11'},
              'install': [{'metadata': {'name': n, 'version': v}} for n, v in {**values, 'memory-os-ai': '4.0.6'}.items()]}
    report['install'][-1]['download_info'] = {'archive_info': {'hashes': {'sha256': hashlib.sha256(wheel.read_bytes()).hexdigest()}}}
    called = []
    monkeypatch.setattr(gate, 'ROOT', tmp_path)
    monkeypatch.setattr(gate, 'guard', lambda p: called.append('guard'))
    monkeypatch.setattr(gate.os, 'setpriority', lambda *a: None)
    monkeypatch.setenv('TRIAL_SECRET', 'synthetic-canary')
    def command(argv, cwd, env, log, monitor):
        assert called == ['guard']
        assert '--dry-run' in argv and '--ignore-installed' in argv and '--only-binary=:all:' in argv
        assert 'TRIAL_SECRET' not in env and env['PIP_CONFIG_FILE'] == gate.os.devnull
        assert Path(env['HOME']) == output / 'home' and monitor is gate.guard
        (output / 'pip-report.json').write_text(json.dumps(report))
        return {'simulated': True}
    monkeypatch.setattr(gate, 'command', command)
    # 4.1.0 setup contract §9: the gate has no default profile; comparisons unchanged.
    monkeypatch.setattr(sys, 'argv', ['tool', '--wheel', str(wheel), '--output', str(output), '--profile', 'semantic'])
    assert gate.main() == 0
    proof = json.loads((output / 'report.json').read_text())
    assert proof['installed'] is False and proof['min_free_bytes'] == minimum


def qualification_script(name, monkeypatch):
    import importlib.util
    monkeypatch.syspath_prepend(str(ROOT / 'scripts'))
    spec = importlib.util.spec_from_file_location(name, ROOT / f'scripts/{name}.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize('override,minimum', [(None, 5_000_000_000), ('3000000000', 3_000_000_000)])
def test_full_suite_guard_uses_shared_threshold_and_keeps_swap_limit(monkeypatch, override, minimum):
    from types import SimpleNamespace
    gate = qualification_script('qualify_405_test_isolation', monkeypatch)
    monkeypatch.delenv('MEMORY_V4_MIN_FREE_BYTES', raising=False)
    if override is not None:
        monkeypatch.setenv('MEMORY_V4_MIN_FREE_BYTES', override)
    monkeypatch.setattr(gate.sys, 'platform', 'darwin')
    monkeypatch.setattr(gate.shutil, 'disk_usage', lambda p: SimpleNamespace(free=minimum))
    monkeypatch.setattr(gate.subprocess, 'run', lambda *a, **kw: SimpleNamespace(returncode=0, stdout='used = 100M'))
    assert gate.resource_sample(True)['min_free_bytes'] == minimum
    monkeypatch.setattr(gate.shutil, 'disk_usage', lambda p: SimpleNamespace(free=minimum - 1))
    with pytest.raises(RuntimeError, match=f'min_free_bytes={minimum}'):
        gate.resource_sample(True)
    monkeypatch.setattr(gate.shutil, 'disk_usage', lambda p: SimpleNamespace(free=minimum))
    monkeypatch.setattr(gate.subprocess, 'run', lambda *a, **kw: SimpleNamespace(returncode=0, stdout='used = 9G'))
    with pytest.raises(RuntimeError, match='Machine guard'):
        gate.resource_sample(True)
    monkeypatch.setattr(gate.subprocess, 'run', lambda *a, **kw: SimpleNamespace(returncode=1, stdout=''))
    with pytest.raises(RuntimeError, match='Swap unavailable'):
        gate.resource_sample(True)


@pytest.mark.parametrize('script', ['qualify_405_test_isolation', 'qualify_distribution_d1a'])
@pytest.mark.parametrize('override,minimum', [(None, 5_000_000_000), ('3000000000', 3_000_000_000),
                                           ('2999999999', None), ('invalid', None)])
def test_qualification_reports_threshold_and_refuses_invalid_before_work(tmp_path, monkeypatch, script, override, minimum):
    from memory_os_v4.ops import provision
    gate = qualification_script(script, monkeypatch)
    monkeypatch.setattr(gate, 'ROOT', tmp_path)
    monkeypatch.delenv('MEMORY_V4_MIN_FREE_BYTES', raising=False)
    if override is not None:
        monkeypatch.setenv('MEMORY_V4_MIN_FREE_BYTES', override)
    output = tmp_path / '.local-qualification/proof'
    monkeypatch.setattr(sys, 'argv', ['tool', '--output', str(output)])
    calls = []
    if script == 'qualify_405_test_isolation':
        for name in ('conftest.py', 'MANIFEST.in'):
            (tmp_path / name).write_text('# synthetic source inventory\n')
        monkeypatch.setattr(gate, 'snapshots', lambda home: {})
        def sample(require_swap):
            calls.append('sample')
            raise RuntimeError('synthetic stop before pytest')
        monkeypatch.setattr(gate, 'resource_sample', sample)
    else:
        monkeypatch.setattr(gate, 'load', lambda *a: provision)
        monkeypatch.setenv('MEMORY_V4_UNRELATED_PRIVATE_SETTING', 'must-not-forward')
        def command(argv, cwd, env, log):
            calls.append('command')
            assert 'MEMORY_V4_UNRELATED_PRIVATE_SETTING' not in env
            assert env.get('MEMORY_V4_MIN_FREE_BYTES') == (str(minimum) if override is not None else None)
            raise RuntimeError('synthetic stop before pytest')
        monkeypatch.setattr(gate, 'command', command)
    assert gate.main() == 1
    proof = json.loads((output / 'report.json').read_text())
    assert not proof['ok']
    if minimum is None:
        assert not calls and 'integer bytes >= 3000000000' in proof['error']
    else:
        assert len(calls) == 1 and proof['min_free_bytes'] == minimum


@pytest.mark.parametrize('override', ['2999999999', 'invalid'])
def test_network_guard_refuses_invalid_override_before_resolution(tmp_path, monkeypatch, override):
    from memory_os_v4.ops.provision import ProvisionError
    gate = qualification_script('qualify_runtime_resolution', monkeypatch)
    monkeypatch.setattr(gate, 'ROOT', tmp_path)
    monkeypatch.setenv('MEMORY_V4_MIN_FREE_BYTES', override)
    output = tmp_path / '.local-qualification/proof'
    monkeypatch.setattr(sys, 'argv', ['tool', '--wheel', str(tmp_path / 'fixture.whl'), '--output', str(output),
                                      '--profile', 'semantic'])  # 4.1.0 setup contract §9
    monkeypatch.setattr(gate, 'command', lambda *a: pytest.fail('must not resolve'))
    monkeypatch.setattr(gate, 'guard', lambda *a: pytest.fail('must validate threshold first'))
    with pytest.raises(ProvisionError, match='integer bytes >= 3000000000'):
        gate.main()
    assert not output.exists()


def test_project_pins_match_shipped_qualified_profile():
    """4.1.0 (contract LEXICAL_PROFILE_4_1_0 §8, §11.1): the exact == locks are checked on the
    shipped constraints file; pyproject.toml carries bounds that must contain the qualified
    versions, with the ML closure under the [semantic] extra."""
    project = tomllib.loads((ROOT / 'pyproject.toml').read_text())['project']
    optional = project['optional-dependencies']
    extras = ('ops', 'brief')
    # Exact == for every package of the qualified profile, and nothing outside it: unchanged rule.
    constraints = [line for line in (runtime.PROFILE.parent / 'qualified_runtime_constraints_v1.txt')
                   .read_text().splitlines() if line and not line.startswith('#')]
    assert runtime.check_constraints(constraints, profile='semantic', extras=extras) == {
        'ok': True, 'mismatches': {}}
    assert sorted(constraints) == sorted(
        name + '==' + version for name, version in runtime.expected_versions(extras=extras).items())
    assert runtime.catalog()['versions']['torch'] == '2.10.0'
    assert runtime.catalog()['versions']['sentence-transformers'] == '5.2.3'
    # Package metadata: bounds containing the qualified version, for the core alone and with extras.
    semantic = project['dependencies'] + optional['semantic']
    assert runtime.check_requirements(semantic)['ok']
    assert runtime.check_requirements(semantic + optional['ops'] + optional['brief'], extras=extras)['ok']
    # Without the [semantic] extra the semantic closure is incomplete, and says which packages.
    bare = runtime.check_requirements(project['dependencies'] + optional['ops'] + optional['brief'],
                                      extras=extras)
    assert not bare['ok'] and {'torch', 'sentence-transformers', 'transformers', 'faiss-cpu'} <= set(
        bare['mismatches'])
    # A bound that excludes the qualified version is refused, package by package.
    for name, version in runtime.expected_versions(extras=extras).items():
        excluded = [text for text in semantic + optional['ops'] + optional['brief']
                    if not text.startswith(name + '>=')] + [name + '>' + version]
        proof = runtime.check_requirements(excluded, extras=extras)
        assert not proof['ok'] and set(proof['mismatches']) == {name}, name


def test_shipped_closure_and_constraints_match_ledger():
    """4.3.1 (Lot 1A, option "historical ledger"): qualified_runtime_closure_v1.json stays the sealed METADATA ledger of
    the 4.0.5 runtime (byte-pinned in test_lexical_packaging_410); the semantic lock regenerated in 4.3.1 keeps its
    closure SHAPE (same package names, same extra groups) and the 29 packages proper to the semantic profile at their
    sealed versions (D4), while the 36 lexical pins move to 4.3.1."""
    resource = runtime.PROFILE.parent
    sealed = json.loads((resource / 'qualified_runtime_closure_v1.json').read_text())
    catalog = runtime.catalog()
    assert set(sealed['versions']) == set(catalog['versions'])
    assert {k: set(v) for k, v in sealed['extra_versions'].items()} == {k: set(v) for k, v in catalog['extra_versions'].items()}
    lexical = runtime.expected_versions(profile='lexical', extras=('ops', 'brief'), cell_id='macos-arm64-py311')
    own = {name: version for name, version in sealed['versions'].items() if name not in lexical}
    assert len(own) == 29 and all(catalog['versions'][name] == version for name, version in own.items())
    actual = dict(line.split('==') for line in (resource / 'qualified_runtime_constraints_v1.txt').read_text().splitlines()
                  if line and not line.startswith('#'))
    assert actual == runtime.expected_versions(extras=('ops', 'brief'))
    assert sealed['source_package_version'] == '4.0.5'
    assert 'mcp-types' not in actual and actual['mcp'] == '1.30.0'


def test_transport_and_optional_drift_refused_without_model():
    values = runtime.expected_versions(extras=('ops', 'brief'))
    for name, version in [('mcp', '2.3.0'), ('cryptography', '46.0.5'), ('tiktoken', '0.13.0')]:
        proof = runtime.compare({**values, name: version}, extras=('ops', 'brief'))
        assert not proof['ok'] and set(proof['mismatches']) == {name}


@pytest.mark.parametrize('name', list(runtime.catalog()['versions']))
def test_exact_guard_refuses_each_drift_even_patch_version(name):
    expected = runtime.catalog()['versions']
    proof = runtime.compare({**expected, name: expected[name] + '.1'})
    assert not proof['ok'] and set(proof['mismatches']) == {name}


def test_missing_package_is_explicit_and_unsafe_loose_metadata_rejected():
    def missing(name):
        raise runtime.metadata.PackageNotFoundError(name)
    proof = runtime.inspect_current(version_getter=missing)
    assert not proof['ok'] and all(v is None for v in proof['actual'].values())
    # 4.1.0: a package that is not installed is "missing", never confused with a version drift.
    assert proof['state'] == 'missing_dependency'
    assert proof['mismatches'] and all(entry['state'] == 'missing' for entry in proof['mismatches'].values())
    requirements = [name + '==' + v for name, v in runtime.catalog()['versions'].items()]
    requirements = [r for r in requirements if not r.startswith('torch==')] + ['torch>=2.10,<2.11']
    # 4.1.0: the exact-pin rule moved from the package metadata to the constraints file of the
    # profile (contract LEXICAL_PROFILE_4_1_0 §8); a loose constraint is refused exactly as before.
    exact = runtime.check_constraints(requirements)
    assert not exact['ok'] and set(exact['mismatches']) == {'torch'}
    assert runtime.check_constraints([name + '==' + v for name, v in runtime.catalog()['versions'].items()])['ok']


def test_metadata_inspection_never_imports_encoder_or_torch():
    code = '''import sys,json
from memory_os_v4.ops.qualified_runtime import inspect_current
print(json.dumps(inspect_current()))
assert 'torch' not in sys.modules and 'sentence_transformers' not in sys.modules
'''
    result = subprocess.run([sys.executable, '-B', '-c', code], capture_output=True, text=True, timeout=10)
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)['profile_id'] == runtime.catalog()['profile_id']


def test_doctor_checks_deployed_versions_not_client_versions(monkeypatch):
    from memory_os_v4.ops import doctor
    values = runtime.catalog()['versions']
    info = {'version': '4.0.5', 'commit': 'a'*40, 'encoding_profile': {'device': 'mps', 'runtime': values}}
    info['capabilities'] = {'schema_version': 1, 'engine': {'version': info['version'], 'commit': info['commit']},
        'store': {'backend': 'sqlite_s1'}, 'encoding': {'profile': info['encoding_profile']},
        'projects': {'registry_sha256': None}, 'brief': {}}
    assert next(c for c in doctor._capabilities(info) if c.area == 'encoder-runtime').status == 'PASS'
    info['encoding_profile']['runtime'] = {**values, 'numpy': '2.5.0'}
    check = next(c for c in doctor._capabilities(info) if c.area == 'encoder-runtime')
    assert check.status == 'FAIL' and 'numpy' in check.detail
    server_values = runtime.expected_versions(extras=('ops', 'brief'))
    info['capabilities']['runtime'] = {'actual': server_values}
    assert next(c for c in doctor._capabilities(info) if c.area == 'server-runtime').status == 'PASS'
    info['capabilities']['runtime']['actual'] = {**server_values, 'mcp': '2.3.0'}
    check = next(c for c in doctor._capabilities(info) if c.area == 'server-runtime')
    assert check.status == 'FAIL' and 'mcp' in check.detail


@pytest.mark.parametrize('warm', [False, True])
def test_server_warm_honors_explicit_retrieval_request(monkeypatch, warm):
    """4.5.0 (Lot 2, D4) repeals the order engine, model, port: the port comes first (``memory_os_v4.startup``)."""
    from types import SimpleNamespace
    from memory_os_v4 import server
    calls = []
    monkeypatch.setenv('MEMORY_V4_STORE_BACKEND', 'sqlite_s1')     # JSONL loads the model in its constructor
    engine = SimpleNamespace(_retrieval_ready=False, load_retrieval=lambda: calls.append('retrieval'))
    monkeypatch.setattr(server, '_open_engine', lambda aborted: calls.append('engine') or engine)
    monkeypatch.setattr(server, '_build_http_app', lambda *a: 'synthetic-app')
    monkeypatch.setattr(server, '_own_the_model', lambda: calls.append('own'))
    # 4.4.0 (I9, R2): uvicorn runs through server._serve_http (its bind hook), no longer uvicorn.run

    def serve(app, host, port, on_bound):
        calls.append('bound')
        on_bound()
        if warm:
            server._startup._thread.join(10)
            assert server._startup.state == 'ready'
    monkeypatch.setattr(server, '_serve_http', serve)
    server._run_http('127.0.0.1', 43219, warm=warm)
    assert calls == (['bound', 'engine', 'own', 'retrieval'] if warm else ['own', 'bound'])
    assert server._startup is None


def test_warm_real_private_sqlite_hydrates_once_after_the_bind(tmp_path, monkeypatch):
    """4.5.0 (Lot 2): formerly "before serving"; the model is still loaded once only."""
    from memory_os_v4 import Config, MemoryV4, server, memory
    from memory_os_v4.embed import HashEmbedder
    calls = []
    cfg = Config(data_dir=str(tmp_path / 'sql'), store_backend='sqlite_s1', work_state=True,
                 embed_model='never-load-neural-fixture')
    with MemoryV4(config=cfg) as engine:
        assert not engine._retrieval_ready and engine.embedder is None
        def synthetic_factory(config):
            calls.append('synthetic-model')
            return HashEmbedder(dim=16)  # no model import/inference/download
        def serve(app, host, port, on_bound):
            calls.append('bound')
            on_bound()
            server._startup._thread.join(10)
            assert engine._retrieval_ready and server._startup.state == 'ready'
        monkeypatch.setattr(memory, '_make_embedder', synthetic_factory)
        monkeypatch.setattr(server, '_open_engine', lambda aborted: engine)
        monkeypatch.setattr(server, '_own_the_model', lambda: None)
        monkeypatch.setattr(server, '_build_http_app', lambda *a: 'synthetic-app')
        monkeypatch.setattr(server, '_serve_http', serve)  # 4.4.0 (I9, R2): uvicorn's bind hook
        server._run_http('127.0.0.1', 43219, warm=True)
        server._run_http('127.0.0.1', 43219, warm=True)
        assert calls == ['bound', 'synthetic-model', 'bound']
