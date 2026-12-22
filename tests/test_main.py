# ruff:file-ignore[boolean-annotated-positional-parameter]
from __future__ import annotations

from http import HTTPStatus
from typing import TYPE_CHECKING, Any
import asyncio
import logging

from defusedxml import ElementTree as ET  # ruff:ignore[camel-case-imported-as-acronym]
import click
import pytest

from livecheck.main import (
    HookError,
    UpdateError,
    do_main,
    execute_hooks,
    extract_restrict_version,
    get_egit_repo,
    get_old_sha,
    get_props,
    main,
    parse_metadata,
    parse_url,
    process_submodules,
    replace_date_in_ebuild,
    str_version,
    update_egit_branch,
)
from livecheck.settings_model import LivecheckSettings

if TYPE_CHECKING:
    from pathlib import Path
    from unittest.mock import Mock

    from _pytest.logging import LogCaptureFixture
    from click.testing import CliRunner
    from pytest_mock import MockerFixture

    from tests.conftest import NiquestsMocker

CP = 'sys-devel/gcc'


@pytest.mark.asyncio
@pytest.mark.parametrize('native', [False, True])
@pytest.mark.parametrize('keep_old', [False, True])
@pytest.mark.parametrize('failure', ['prepare', 'download', 'source_digest', 'archive_digest'])
async def test_do_main_crates_failure_restores_ebuild(mocker: MockerFixture, tmp_path: Path, *,
                                                      native: bool, keep_old: bool,
                                                      failure: str) -> None:
    ebuild = tmp_path / 'cat' / 'pkg' / 'pkg-1.0.ebuild'
    ebuild.parent.mkdir(parents=True)
    original = 'SRC_URI="https://example.com/${P}-crates.tar.xz"\nEGIT_COMMIT="abcdef1"\n'
    ebuild.write_text(original, encoding='utf-8')
    manifest = ebuild.parent / 'Manifest'
    original_manifest = 'DIST pkg-1.0.tar.gz 1 BLAKE2B a SHA512 b\n'
    manifest.write_text(original_manifest, encoding='utf-8')
    settings = LivecheckSettings(auto_update_flag=True,
                                 crates_packages={'cat/pkg': True},
                                 crates_mode={'cat/pkg': 'native' if native else 'archive'},
                                 keep_old_flag=keep_old)
    mocker.patch('livecheck.main.check_crates_requirements', return_value=True)
    mocker.patch('livecheck.main.get_old_sha', return_value='abcdef1')
    digest_results = iter([True, False] if failure ==
                          'archive_digest' else [failure != 'source_digest'])

    def digest(_: str) -> bool:
        manifest.write_text('DIST pkg-2.0.tar.gz 2 BLAKE2B c SHA512 d\n', encoding='utf-8')
        return next(digest_results)

    mocker.patch('livecheck.main.digest_ebuild', side_effect=digest)
    mocker.patch('livecheck.main.get_fetch_map', return_value={'pkg-2.0.tar.gz': ()})
    if failure == 'prepare':
        mocker.patch(('livecheck.main.remove_native_crates'
                      if native else 'livecheck.main.remove_crates_url'),
                     side_effect=RuntimeError('Invalid SRC_URI'))
    update = mocker.patch(
        ('livecheck.main.update_native_crates_ebuild'
         if native else 'livecheck.main.update_crates_ebuild'),
        return_value=original,
        side_effect=RuntimeError('Download failed') if failure == 'download' else None)
    hook = mocker.patch('livecheck.main.execute_hooks')
    with pytest.raises(RuntimeError):
        await do_main(cat='cat',
                      ebuild_version='1.0',
                      hash_date='',
                      hook_dir=None,
                      last_version='2.0',
                      pkg='pkg',
                      search_dir=tmp_path,
                      settings=settings,
                      top_hash='abcdef2',
                      url='')
    assert update.await_count == (0 if failure in {'prepare', 'source_digest'} else 1)
    assert ebuild.read_text(encoding='utf-8') == original
    assert manifest.read_text(encoding='utf-8') == original_manifest
    assert not (ebuild.parent / 'pkg-2.0.ebuild').exists()
    assert all(call.args[1] != 'post' for call in hook.await_args_list)


@pytest.mark.asyncio
@pytest.mark.parametrize('crates', ['CRATES="old@1.0.0"\n', ''])
async def test_do_main_native_crates_updates_before_digest(mocker: MockerFixture, tmp_path: Path,
                                                           crates: str) -> None:
    ebuild = tmp_path / 'cat' / 'pkg' / 'pkg-1.0.ebuild'
    ebuild.parent.mkdir(parents=True)
    ebuild.write_text(
        f'EAPI=8\n{crates}inherit cargo pypi\n'
        'SRC_URI+=" https://example.com/${P}-crates.tar.xz"\n',
        encoding='utf-8')
    source = tmp_path / 'source'
    source.mkdir()
    (source / 'Cargo.toml').write_text('[workspace]\n', encoding='utf-8')
    (source / 'Cargo.lock').write_text(
        'version = 3\n[[package]]\nname = "example"\nversion = "2.0.0"\n'
        'source = "registry+https://github.com/rust-lang/crates.io-index"\n',
        encoding='utf-8')
    search = mocker.patch('livecheck.special.crates.search_ebuild',
                          return_value=(str(source), str(tmp_path)))
    digest_contents = []

    def digest(filename: str) -> bool:
        digest_contents.append(
            ebuild.with_name(filename.rsplit('/', 1)[-1]).read_text(encoding='utf-8'))
        return True

    mocker.patch('livecheck.main.digest_ebuild', side_effect=digest)
    mocker.patch('livecheck.main.get_fetch_map', return_value={})
    requirements = mocker.patch('livecheck.main.check_crates_requirements', return_value=False)
    archive = mocker.patch('livecheck.main.update_crates_ebuild')
    hooks = mocker.patch('livecheck.main.execute_hooks')
    await do_main(cat='cat',
                  ebuild_version='1.0',
                  hash_date='',
                  hook_dir=None,
                  last_version='2.0',
                  pkg='pkg',
                  search_dir=tmp_path,
                  settings=LivecheckSettings(auto_update_flag=True,
                                             crates_packages={'cat/pkg': True},
                                             crates_mode={'cat/pkg': 'native'},
                                             crates_path={'cat/pkg': 'rust'}),
                  top_hash='',
                  url='')
    result = ebuild.with_name('pkg-2.0.ebuild').read_text(encoding='utf-8')
    assert 'example@2.0.0' in result
    assert '${CARGO_CRATE_URIS}' in result
    assert '-crates.tar.xz' not in result
    assert 'old@1.0.0' not in result
    assert len(digest_contents) == 2
    assert 'old@' not in digest_contents[0]
    assert 'CARGO_CRATE_URIS' not in digest_contents[0]
    assert '-crates.tar.xz' not in digest_contents[0]
    assert digest_contents[1] == result
    search.assert_awaited_once_with(str(ebuild.with_name('pkg-2.0.ebuild')), 'Cargo.lock', 'rust')
    requirements.assert_not_called()
    archive.assert_not_awaited()
    assert any(call.args[1] == 'post' for call in hooks.await_args_list)


@pytest.mark.asyncio
@pytest.mark.parametrize('keep_old', [False, True])
@pytest.mark.parametrize('manifest', ['DIST pkg-1.0.tar.gz 1 BLAKE2B a SHA512 b\n', None])
async def test_do_main_digest_failure_restores_manifest(mocker: MockerFixture, tmp_path: Path, *,
                                                        keep_old: bool,
                                                        manifest: str | None) -> None:
    package_dir = tmp_path / 'cat' / 'pkg'
    package_dir.mkdir(parents=True)
    (package_dir / 'pkg-1.0.ebuild').write_text('SRC_URI="https://example.com/${P}.tar.gz"\n',
                                                encoding='utf-8')
    manifest_path = package_dir / 'Manifest'
    if manifest is not None:
        manifest_path.write_text(manifest, encoding='utf-8')

    def digest(_: str) -> bool:
        manifest_path.write_text('DIST pkg-2.0.tar.gz 1 BLAKE2B c SHA512 d\n', encoding='utf-8')
        return False

    mocker.patch('livecheck.main.digest_ebuild', side_effect=digest)
    mocker.patch('livecheck.main.get_fetch_map', return_value={})
    with pytest.raises(UpdateError):
        await do_main(cat='cat',
                      ebuild_version='1.0',
                      hash_date='',
                      hook_dir=None,
                      last_version='2.0',
                      pkg='pkg',
                      search_dir=tmp_path,
                      settings=LivecheckSettings(auto_update_flag=True, keep_old_flag=keep_old),
                      top_hash='',
                      url='')
    assert (package_dir / 'pkg-1.0.ebuild').exists()
    assert not (package_dir / 'pkg-2.0.ebuild').exists()
    assert (manifest_path.read_text(
        encoding='utf-8') if manifest_path.exists() else None) == manifest


@pytest.mark.asyncio
@pytest.mark.parametrize('keep_old', [False, True])
async def test_do_main_digest_failure_restores_ebuild_content(mocker: MockerFixture, tmp_path: Path,
                                                              *, keep_old: bool) -> None:
    ebuild = tmp_path / 'cat' / 'pkg' / 'pkg-1.0.ebuild'
    ebuild.parent.mkdir(parents=True)
    original = 'SRC_URI="https://example.com/${P}.tar.gz"\nEGIT_COMMIT="abcdef1"\n'
    ebuild.write_text(original, encoding='utf-8')
    mocker.patch('livecheck.main.get_old_sha', return_value='abcdef1')
    mocker.patch('livecheck.main.digest_ebuild', return_value=False)
    mocker.patch('livecheck.main.get_fetch_map', return_value={})
    with pytest.raises(UpdateError, match=r'pkg-2\.0\.ebuild$'):
        await do_main(cat='cat',
                      ebuild_version='1.0',
                      hash_date='',
                      hook_dir=None,
                      last_version='2.0',
                      pkg='pkg',
                      search_dir=tmp_path,
                      settings=LivecheckSettings(auto_update_flag=True, keep_old_flag=keep_old),
                      top_hash='abcdef2',
                      url='')
    assert ebuild.read_text(encoding='utf-8') == original
    assert not (ebuild.parent / 'pkg-2.0.ebuild').exists()


@pytest.mark.parametrize('parallel', [1, 3])
@pytest.mark.parametrize('status', [HTTPStatus.FORBIDDEN, HTTPStatus.OK])
def test_main_reports_http_detection_failures(mocker: MockerFixture, runner: CliRunner,
                                              tmp_path: Path, requests_mock: NiquestsMocker,
                                              parallel: int, status: HTTPStatus) -> None:
    packages = ('first', 'second', 'third')
    settings = LivecheckSettings(type_packages={f'cat/{pkg}': 'regex'
                                                for pkg in packages},
                                 custom_livechecks={
                                     f'cat/{pkg}': (f'https://example.com/{pkg}', r'(2\.0)')
                                     for pkg in packages
                                 })
    mocker.patch('livecheck.main.chdir')
    mocker.patch('livecheck.main.setup_logging')
    mocker.patch('livecheck.main.gather_settings', return_value=settings)
    mocker.patch('livecheck.main.get_repository_root_if_inside',
                 return_value=(str(tmp_path), 'repo'))
    mocker.patch('livecheck.main.get_highest_matches',
                 return_value=[f'cat/{pkg}-1.0' for pkg in packages])
    mocker.patch('livecheck.main.get_src_uris', return_value=())
    mocker.patch('livecheck.main.get_egit_repo', return_value=('', ''))
    for pkg in packages:
        requests_mock.get(f'https://example.com/{pkg}',
                          text='no releases' if pkg == 'second' else '2.0',
                          status_code=status if pkg == 'second' else HTTPStatus.OK)
    process = mocker.patch('livecheck.main.do_main')
    result = runner.invoke(
        main,
        ['-W',
         str(tmp_path), '--parallel',
         str(parallel), *(f'cat/{pkg}' for pkg in packages)])
    assert result.exit_code == (1 if status == HTTPStatus.FORBIDDEN else 0)
    assert sorted(call.kwargs['pkg'] for call in process.await_args_list) == ['first', 'third']
    assert 'Traceback' not in result.output


def _patch_main_resolved_executables(mocker: MockerFixture) -> None:
    """Stub PATH resolution so git workflows in do_main need no portage tools."""
    mocker.patch('livecheck.main.which', side_effect=lambda name: f'/fake/bin/{name}')


def test_update_egit_branch_adds_branch_after_commit() -> None:
    content = 'EGIT_REPO_URI="https://github.com/org/repo"\nEGIT_COMMIT="abc"\n'
    assert update_egit_branch(content, '2.9') == ('EGIT_REPO_URI="https://github.com/org/repo"\n'
                                                  'EGIT_COMMIT="abc"\n'
                                                  'EGIT_BRANCH="2.9"\n')


def test_update_egit_branch_replaces_existing_branch() -> None:
    content = 'EGIT_REPO_URI="https://github.com/org/repo"\nEGIT_BRANCH="2.8"\n'
    assert update_egit_branch(
        content, '2.9') == ('EGIT_REPO_URI="https://github.com/org/repo"\nEGIT_BRANCH="2.9"\n')


def test_update_egit_branch_returns_unchanged_when_no_anchor() -> None:
    content = 'SHA="abc"\nKEYWORDS="amd64"\n'
    assert update_egit_branch(content, '2.9') == content


def test_update_egit_branch_returns_unchanged_when_branch_empty() -> None:
    content = 'EGIT_COMMIT="abc"\n'
    assert update_egit_branch(content, '') == content


@pytest.mark.parametrize(('eapi', 'branch', 'version', 'expected'),
                         [('8', '2.10', '2.10.4', '$(ver_cut 1-2)'),
                          ('8', 'v2.10', '2.10.4', 'v$(ver_cut 1-2)'),
                          ('8', '2', '2.10.4', '$(ver_cut 1)'),
                          ('8', '2.11.0', '2.11.0-r1', '$(ver_cut 1-3)'),
                          ("'7'", '2.10', '2.10.4', '$(ver_cut 1-2)'),
                          ('8', '2.10', '2.11.0', '2.10'), ('8', 'main', '2.11.0', 'main'),
                          ('6', '2.10', '2.10.4', '2.10')])
def test_update_egit_branch_writes_version_series_expression(eapi: str, branch: str, version: str,
                                                             expected: str) -> None:
    content = f'EAPI={eapi}\nEGIT_COMMIT="abc"\nEGIT_BRANCH="2.9"\n'
    assert update_egit_branch(
        content, branch,
        version=version) == f'EAPI={eapi}\nEGIT_COMMIT="abc"\nEGIT_BRANCH="{expected}"\n'


def test_replace_date_in_ebuild_full_date() -> None:
    ebuild = '20230101'
    new_date = '20240101'
    result = replace_date_in_ebuild(ebuild, new_date, CP)
    assert result == '20240101'


def test_replace_date_in_ebuild_short_date() -> None:
    ebuild = '1.2.2_p230101-r1'
    new_date = '20240101'
    result = replace_date_in_ebuild(ebuild, new_date, CP)
    assert result == '1.2.2_p240101'


def test_replace_date_in_ebuild_no_change() -> None:
    ebuild = '20230101-r1'
    new_date = '20230101'
    result = replace_date_in_ebuild(ebuild, new_date, CP)
    assert result == '20230101-r1'


def test_replace_date_in_ebuild_invalid_date() -> None:
    ebuild = '2023'
    new_date = '20240101'
    result = replace_date_in_ebuild(ebuild, new_date, CP)
    assert result == '2023'


def test_replace_date_in_ebuild_invalid_date2() -> None:
    ebuild = '12.0.1_p231124'
    new_date = '20240102'
    result = replace_date_in_ebuild(ebuild, new_date, CP)
    assert result == '12.0.1_p240102'


def test_replace_date_in_ebuild_invalid_date3() -> None:
    ebuild = '231124'
    new_date = '20240102'
    result = replace_date_in_ebuild(ebuild, new_date, CP)
    assert result == '240102'


def test_replace_date_in_ebuild_version_change() -> None:
    ebuild = '1.0.0_p20230101'
    new_date = '20240101'
    result = replace_date_in_ebuild(ebuild, new_date, CP)
    assert result == '1.0.0_p20240101'


@pytest.fixture
def mock_settings(mocker: MockerFixture) -> Any:
    settings = mocker.MagicMock()
    settings.auto_update_flag = False
    settings.composer_packages = set()
    settings.crates_packages = {}
    settings.crates_path = {}
    settings.custom_livechecks = {}
    settings.dotnet_packages = {}
    settings.dotnet_projects = set()
    settings.git_flag = False
    settings.go_sum_uri = set()
    settings.gomodule_ignore_errors = {}
    settings.gomodule_packages = set()
    settings.jetbrains_packages = set()
    settings.keep_old = {}
    settings.keep_old_flag = False
    settings.no_auto_update = set()
    settings.nodejs_packages = set()
    settings.nodejs_package_managers = {}
    settings.default_package_manager = 'npm'
    settings.get_archive_mode = mocker.Mock(return_value='version')
    settings.get_package_manager = mocker.Mock(
        side_effect=lambda cp: settings.nodejs_package_managers.get(
            cp, settings.default_package_manager))
    settings.maven_packages = set()
    settings.progress_flag = False
    settings.sha_sources = {}
    settings.sync_version = {}
    settings.type_packages = {}
    settings.yarn_base_packages = set()
    return settings


@pytest.mark.asyncio
async def test_do_main_no_update(mocker: MockerFixture, tmp_path: Path,
                                 mock_settings: Mock) -> None:
    cat = 'cat'
    pkg = 'pkg'
    ebuild_version = '1.0.0'
    last_version = '1.0.0'
    top_hash = ''
    hash_date = ''
    url = ''
    hook_dir = None
    search_dir = tmp_path
    ebuild_path = tmp_path / f'{cat}/{pkg}/{pkg}-1.0.0.ebuild'
    ebuild_path.parent.mkdir(parents=True)
    ebuild_path.write_text('EAPI=8\n', encoding='utf-8')
    mocker.patch('livecheck.main.log')
    mocker.patch('livecheck.main.get_old_sha', return_value='')
    mocker.patch('livecheck.main.replace_date_in_ebuild', side_effect=lambda v, _, __: v)
    mocker.patch('livecheck.main.remove_leading_zeros', side_effect=lambda v: v)
    mock_compare = mocker.patch('livecheck.main.compare_versions', return_value=False)
    await do_main(cat=cat,
                  ebuild_version=ebuild_version,
                  hash_date=hash_date,
                  hook_dir=hook_dir,
                  last_version=last_version,
                  pkg=pkg,
                  search_dir=search_dir,
                  settings=mock_settings,
                  top_hash=top_hash,
                  url=url)
    mock_compare.assert_called_once_with(ebuild_version, last_version)


@pytest.mark.asyncio
async def test_do_main_update_with_sha(mocker: MockerFixture, tmp_path: Path,
                                       mock_settings: Mock) -> None:
    cat = 'cat'
    pkg = 'pkg'
    ebuild_version = '1.0.0'
    last_version = '1.0.1'
    top_hash = 'abcdef1'
    hash_date = ''
    url = 'https://example.com'
    hook_dir = None
    search_dir = tmp_path
    cp = f'{cat}/{pkg}'
    ebuild_path = tmp_path / f'{cat}/{pkg}/{pkg}-1.0.0.ebuild'
    ebuild_path.parent.mkdir(parents=True)
    ebuild_path.write_text('SHA="1234567"\n', encoding='utf-8')
    mock_settings.sha_sources = {}
    mock_settings.auto_update_flag = True
    mocker.patch('livecheck.main.get_old_sha', return_value='1234567')
    mocker.patch('livecheck.main.replace_date_in_ebuild', side_effect=lambda v, _, __: v)
    mocker.patch('livecheck.main.remove_leading_zeros', side_effect=lambda v: v)
    mocker.patch('livecheck.main.compare_versions', return_value=True)
    mocker.patch('livecheck.main.catpkg_catpkgsplit', return_value=(cp, cat, pkg, last_version))
    mocker.patch('livecheck.main.catpkgsplit2', return_value=(cat, pkg, last_version, 'r0'))
    mocker.patch('livecheck.main.str_version', side_effect=lambda v, _: v)
    mocker.patch('livecheck.main.digest_ebuild', return_value=True)
    mocker.patch('livecheck.main.get_fetch_map', new_callable=mocker.AsyncMock, return_value={})
    mocker.patch('livecheck.main.is_sha', return_value=True)
    mocker.patch('livecheck.main.process_submodules', side_effect=lambda *a, **_: a[1])
    mocker.patch('livecheck.main.execute_hooks')
    mock_anyio_path_instance = mocker.AsyncMock()
    mock_anyio_path_instance.read_text = mocker.AsyncMock(return_value='SHA="1234567"\n')
    mock_anyio_path_instance.write_text = mocker.AsyncMock()
    mocker.patch('livecheck.main.AnyioPath', return_value=mock_anyio_path_instance)
    mock_write = mock_anyio_path_instance.write_text
    mocker.patch('livecheck.main.get_aux',
                 new_callable=mocker.AsyncMock,
                 return_value=['https://homepage'])
    mock_async_proc = mocker.AsyncMock()
    mock_async_proc.wait = mocker.AsyncMock(return_value=0)
    mocker.patch('livecheck.main.asyncio.create_subprocess_exec', return_value=mock_async_proc)
    await do_main(cat=cat,
                  ebuild_version=ebuild_version,
                  hash_date=hash_date,
                  hook_dir=hook_dir,
                  last_version=last_version,
                  pkg=pkg,
                  search_dir=search_dir,
                  settings=mock_settings,
                  top_hash=top_hash,
                  url=url)
    mock_write.assert_called_once_with('abcdef1', encoding='utf-8')


@pytest.mark.asyncio
async def test_do_main_with_sha_source_and_no_top_hash(mocker: MockerFixture, tmp_path: Path,
                                                       mock_settings: Mock) -> None:
    cat = 'cat'
    pkg = 'pkg'
    ebuild_version = '1.0.0'
    last_version = '1.0.1'
    top_hash = ''
    hash_date = ''
    url = 'https://example.com'
    hook_dir = None
    search_dir = tmp_path
    cp = f'{cat}/{pkg}'
    ebuild_path = tmp_path / f'{cat}/{pkg}/{pkg}-1.0.0.ebuild'
    ebuild_path.parent.mkdir(parents=True)
    ebuild_path.write_text('SHA="1234567"\n', encoding='utf-8')
    mock_settings.sha_sources = {cp: 'https://sha.example.com'}
    mocker.patch('livecheck.main.parse_url', return_value=('', '', '', ''))
    mocker.patch('livecheck.main.get_old_sha', return_value='1234567')
    mocker.patch('livecheck.main.replace_date_in_ebuild', side_effect=lambda v, _, __: v)
    mocker.patch('livecheck.main.remove_leading_zeros', side_effect=lambda v: v)
    mocker.patch('livecheck.main.compare_versions', return_value=False)
    mock_anyio_path_instance = mocker.AsyncMock()
    mock_anyio_path_instance.write_text = mocker.AsyncMock()
    mocker.patch('livecheck.main.AnyioPath', return_value=mock_anyio_path_instance)
    mock_write = mock_anyio_path_instance.write_text
    await do_main(cat=cat,
                  ebuild_version=ebuild_version,
                  pkg=pkg,
                  search_dir=search_dir,
                  settings=mock_settings,
                  last_version=last_version,
                  top_hash=top_hash,
                  hash_date=hash_date,
                  url=url,
                  hook_dir=hook_dir)
    mock_write.assert_not_called()


@pytest.mark.asyncio
async def test_do_main_sha_sources_parse_url_fixes(mocker: MockerFixture, tmp_path: Path,
                                                   mock_settings: Mock) -> None:
    cat = 'cat'
    pkg = 'pkg'
    ebuild_version = '1.0.0'
    top_hash = ''
    hash_date = '20250101'
    url = 'https://example.com'
    hook_dir = None
    search_dir = tmp_path
    cp = f'{cat}/{pkg}'
    ebuild_path = tmp_path / f'{cat}/{pkg}/{pkg}-1.0.0.ebuild'
    ebuild_path.parent.mkdir(parents=True)
    ebuild_path.write_text('SHA="1234567"\n', encoding='utf-8')
    # settings.sha_sources.get() returns a value
    mock_settings.sha_sources = {cp: 'https://sha.example.com'}
    mocker.patch('livecheck.main.parse_url', return_value=('', 'top_hash', '20250101', ''))
    mocker.patch('livecheck.main.get_old_sha', return_value='12345678')
    mocker.patch('livecheck.main.replace_date_in_ebuild', side_effect=lambda v, _, __: v)
    mocker.patch('livecheck.main.remove_leading_zeros', side_effect=lambda v: v)
    mocker.patch('livecheck.main.compare_versions', return_value=True)
    mock_anyio_path_instance = mocker.AsyncMock()
    mock_anyio_path_instance.write_text = mocker.AsyncMock()
    mocker.patch('livecheck.main.AnyioPath', return_value=mock_anyio_path_instance)
    mock_write = mock_anyio_path_instance.write_text
    await do_main(cat=cat,
                  ebuild_version=ebuild_version,
                  pkg=pkg,
                  search_dir=search_dir,
                  settings=mock_settings,
                  last_version='',
                  top_hash=top_hash,
                  hash_date=hash_date,
                  url=url,
                  hook_dir=hook_dir)
    mock_write.assert_not_called()


@pytest.mark.asyncio
async def test_do_main_sha_source_releases_ignore_existing_branch(mocker: MockerFixture,
                                                                  tmp_path: Path,
                                                                  mock_settings: Mock) -> None:
    cat = 'cat'
    pkg = 'pkg'
    ebuild_version = '1.0.0'
    last_version = '1.0.1'
    source = 'https://github.com/org/repo/releases'
    cp = f'{cat}/{pkg}'
    ebuild_path = tmp_path / cp / f'{pkg}-{ebuild_version}.ebuild'
    ebuild_path.parent.mkdir(parents=True)
    ebuild_path.write_text('EGIT_COMMIT="old_sha"\n', encoding='utf-8')
    mock_settings.branches = {cp: '1.0'}
    mock_settings.sha_sources = {cp: source}
    top_hash = 'b' * 40
    parse_url_mock = mocker.patch('livecheck.main.parse_url',
                                  new_callable=mocker.AsyncMock,
                                  return_value=('', top_hash, '', ''))
    branch_mock = mocker.patch('livecheck.main.get_github_branch_for_commit',
                               new_callable=mocker.AsyncMock,
                               return_value='1.0')
    mocker.patch('livecheck.main.get_old_sha', return_value='a' * 40)
    mocker.patch('livecheck.main.remove_leading_zeros', side_effect=lambda v: v)
    mocker.patch('livecheck.main.compare_versions', return_value=False)

    await do_main(cat=cat,
                  ebuild_version=ebuild_version,
                  hash_date='',
                  hook_dir=None,
                  last_version=last_version,
                  pkg=pkg,
                  search_dir=tmp_path,
                  settings=mock_settings,
                  top_hash='',
                  url='https://example.com')

    parse_settings = parse_url_mock.call_args.args[2]
    assert parse_settings is not mock_settings
    assert cp not in parse_settings.branches
    branch_mock.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize('resolved_branch', ['1.0', ''])
async def test_do_main_sha_source_releases_resolves_branch_on_update(mocker: MockerFixture,
                                                                     tmp_path: Path,
                                                                     mock_settings: Mock,
                                                                     resolved_branch: str) -> None:
    cat = 'cat'
    pkg = 'pkg'
    ebuild_version = '1.0.0'
    last_version = '1.0.1'
    source = 'https://github.com/org/repo/releases'
    cp = f'{cat}/{pkg}'
    ebuild_path = tmp_path / cp / f'{pkg}-{ebuild_version}.ebuild'
    ebuild_path.parent.mkdir(parents=True)
    ebuild_path.write_text('EGIT_COMMIT="a"\nEGIT_BRANCH="old"\n', encoding='utf-8')
    mock_settings.auto_update_flag = True
    mock_settings.branches = {cp: 'old'}
    mock_settings.sha_sources = {cp: source}
    top_hash = 'b' * 40
    old_sha = 'a' * 40
    mocker.patch('livecheck.main.parse_url',
                 new_callable=mocker.AsyncMock,
                 return_value=('', top_hash, '', ''))
    branch_mock = mocker.patch('livecheck.main.get_github_branch_for_commit',
                               new_callable=mocker.AsyncMock,
                               return_value=resolved_branch)
    update_egit = mocker.patch('livecheck.main.update_egit_branch',
                               side_effect=lambda c, *_, **__: c)
    mocker.patch('livecheck.main.get_old_sha', return_value=old_sha)
    mocker.patch('livecheck.main.replace_date_in_ebuild', side_effect=lambda v, _, __: v)
    mocker.patch('livecheck.main.remove_leading_zeros', side_effect=lambda v: v)
    mocker.patch('livecheck.main.compare_versions', return_value=True)
    mocker.patch('livecheck.main.catpkg_catpkgsplit', return_value=(cp, cat, pkg, last_version))
    mocker.patch('livecheck.main.catpkgsplit2', return_value=(cat, pkg, last_version, 'r0'))
    mocker.patch('livecheck.main.str_version', side_effect=lambda v, _: v)
    mocker.patch('livecheck.main.digest_ebuild', return_value=True)
    mocker.patch('livecheck.main.get_fetch_map', new_callable=mocker.AsyncMock, return_value={})
    mocker.patch('livecheck.main.is_sha', return_value=True)
    mocker.patch('livecheck.main.process_submodules', side_effect=lambda *a, **_: a[2])
    mocker.patch('livecheck.main.execute_hooks')
    anyio_path_instance = mocker.AsyncMock()
    anyio_path_instance.read_text = mocker.AsyncMock(
        return_value='EGIT_COMMIT="a"\nEGIT_BRANCH="old"\n')
    anyio_path_instance.write_text = mocker.AsyncMock()
    mocker.patch('livecheck.main.AnyioPath', return_value=anyio_path_instance)
    mocker.patch('livecheck.main.get_aux',
                 new_callable=mocker.AsyncMock,
                 return_value=['https://homepage'])
    proc = mocker.AsyncMock()
    proc.wait = mocker.AsyncMock(return_value=0)
    mocker.patch('livecheck.main.asyncio.create_subprocess_exec', return_value=proc)
    await do_main(cat=cat,
                  ebuild_version=ebuild_version,
                  hash_date='',
                  hook_dir=None,
                  last_version=last_version,
                  pkg=pkg,
                  search_dir=tmp_path,
                  settings=mock_settings,
                  top_hash='',
                  url=source)
    branch_mock.assert_awaited_once_with(source, last_version, top_hash)
    update_egit.assert_called_once_with(mocker.ANY, resolved_branch, version=last_version)


@pytest.mark.asyncio
async def test_do_main_sha_source_releases_skips_branch_when_sha_unchanged(
        mocker: MockerFixture, tmp_path: Path, mock_settings: Mock) -> None:
    cat = 'cat'
    pkg = 'pkg'
    ebuild_version = '1.0.0'
    last_version = '1.0.1'
    source = 'https://github.com/org/repo/releases'
    cp = f'{cat}/{pkg}'
    ebuild_path = tmp_path / cp / f'{pkg}-{ebuild_version}.ebuild'
    ebuild_path.parent.mkdir(parents=True)
    ebuild_path.write_text('EGIT_COMMIT="a"\n', encoding='utf-8')
    same_sha = 'a' * 40
    mock_settings.auto_update_flag = True
    mock_settings.sha_sources = {cp: source}
    mocker.patch('livecheck.main.parse_url',
                 new_callable=mocker.AsyncMock,
                 return_value=('', same_sha, '', ''))
    branch_mock = mocker.patch('livecheck.main.get_github_branch_for_commit',
                               new_callable=mocker.AsyncMock,
                               return_value='1.0')
    mocker.patch('livecheck.main.get_old_sha', return_value=same_sha)
    mocker.patch('livecheck.main.replace_date_in_ebuild', side_effect=lambda v, _, __: v)
    mocker.patch('livecheck.main.remove_leading_zeros', side_effect=lambda v: v)
    mocker.patch('livecheck.main.compare_versions', return_value=True)
    mocker.patch('livecheck.main.catpkg_catpkgsplit', return_value=(cp, cat, pkg, last_version))
    mocker.patch('livecheck.main.catpkgsplit2', return_value=(cat, pkg, last_version, 'r0'))
    mocker.patch('livecheck.main.str_version', side_effect=lambda v, _: v)
    mocker.patch('livecheck.main.digest_ebuild', return_value=True)
    mocker.patch('livecheck.main.get_fetch_map', new_callable=mocker.AsyncMock, return_value={})
    mocker.patch('livecheck.main.is_sha', return_value=True)
    mocker.patch('livecheck.main.process_submodules', side_effect=lambda *a, **_: a[2])
    mocker.patch('livecheck.main.execute_hooks')
    anyio_path_instance = mocker.AsyncMock()
    anyio_path_instance.read_text = mocker.AsyncMock(return_value='EGIT_COMMIT="a"\n')
    anyio_path_instance.write_text = mocker.AsyncMock()
    mocker.patch('livecheck.main.AnyioPath', return_value=anyio_path_instance)
    mocker.patch('livecheck.main.get_aux',
                 new_callable=mocker.AsyncMock,
                 return_value=['https://homepage'])
    proc = mocker.AsyncMock()
    proc.wait = mocker.AsyncMock(return_value=0)
    mocker.patch('livecheck.main.asyncio.create_subprocess_exec', return_value=proc)
    await do_main(cat=cat,
                  ebuild_version=ebuild_version,
                  hash_date='',
                  hook_dir=None,
                  last_version=last_version,
                  pkg=pkg,
                  search_dir=tmp_path,
                  settings=mock_settings,
                  top_hash='',
                  url=source)
    branch_mock.assert_not_called()


@pytest.mark.asyncio
async def test_do_main_logs_update_not_possible_when_requirements_fail(
        mocker: MockerFixture, tmp_path: Path, mock_settings: Mock) -> None:
    cat = 'cat'
    pkg = 'pkg'
    ebuild_version = '1.0.0'
    last_version = '1.0.1'
    top_hash = 'abcdef1'
    hash_date = ''
    url = 'https://example.com'
    hook_dir = None
    search_dir = tmp_path
    cp = f'{cat}/{pkg}'
    ebuild_path = tmp_path / f'{cat}/{pkg}/{pkg}-1.0.0.ebuild'
    ebuild_path.parent.mkdir(parents=True)
    ebuild_path.write_text('SHA="1234567"\n', encoding='utf-8')
    mock_settings.auto_update_flag = True
    mock_settings.composer_packages = set()
    mock_settings.maven_packages = set()
    mock_settings.dotnet_projects = {cp}
    mock_settings.yarn_base_packages = set()
    mock_settings.nodejs_packages = set()
    mock_settings.gomodule_packages = set()
    mocker.patch('livecheck.main.get_old_sha', return_value='1234567')
    mocker.patch('livecheck.main.replace_date_in_ebuild', side_effect=lambda v, _, __: v)
    mocker.patch('livecheck.main.remove_leading_zeros', side_effect=lambda v: v)
    mocker.patch('livecheck.main.compare_versions', return_value=True)
    mocker.patch('livecheck.main.catpkg_catpkgsplit', return_value=(cp, cat, pkg, last_version))
    mocker.patch('livecheck.main.catpkgsplit2', return_value=(cat, pkg, last_version, 'r0'))
    mocker.patch('livecheck.main.str_version', side_effect=lambda v, _: v)
    mocker.patch('livecheck.main.digest_ebuild', return_value=True)
    mocker.patch('livecheck.main.get_fetch_map', new_callable=mocker.AsyncMock, return_value={})
    mocker.patch('livecheck.main.is_sha', return_value=True)
    mocker.patch('livecheck.main.process_submodules', side_effect=lambda *a, **_: a[1])
    mocker.patch('livecheck.main.execute_hooks')
    mock_anyio_path_instance = mocker.AsyncMock()
    mock_anyio_path_instance.read_text = mocker.AsyncMock(return_value='SHA="1234567"\n')
    mock_anyio_path_instance.write_text = mocker.AsyncMock()
    mocker.patch('livecheck.main.AnyioPath', return_value=mock_anyio_path_instance)
    mocker.patch('livecheck.main.get_aux',
                 new_callable=mocker.AsyncMock,
                 return_value=['https://homepage'])
    mock_async_proc = mocker.AsyncMock()
    mock_async_proc.wait = mocker.AsyncMock(return_value=0)
    mocker.patch('livecheck.main.asyncio.create_subprocess_exec', return_value=mock_async_proc)
    mocker.patch('livecheck.main.check_dotnet_requirements', return_value=False)
    mocker.patch('livecheck.main.check_composer_requirements', return_value=True)
    mocker.patch('livecheck.main.check_yarn_requirements', return_value=True)
    mocker.patch('livecheck.main.check_nodejs_requirements', return_value=True)
    mocker.patch('livecheck.main.check_gomodule_requirements', return_value=True)
    mock_log = mocker.patch('livecheck.main.log')
    await do_main(cat=cat,
                  ebuild_version=ebuild_version,
                  hash_date=hash_date,
                  hook_dir=hook_dir,
                  last_version=last_version,
                  pkg=pkg,
                  search_dir=search_dir,
                  settings=mock_settings,
                  top_hash=top_hash,
                  url=url)
    mock_log.warning.assert_any_call('Update is not possible.')


@pytest.mark.asyncio
async def test_do_main_keep_old_true_git_flag_true(mocker: MockerFixture, tmp_path: Path,
                                                   mock_settings: Mock) -> None:
    cat = 'cat'
    pkg = 'pkg'
    ebuild_version = '1.0.0'
    last_version = '1.0.1'
    top_hash = 'abcdef1'
    hash_date = ''
    url = 'https://example.com'
    hook_dir = None
    search_dir = tmp_path
    cp = f'{cat}/{pkg}'
    ebuild_path = tmp_path / f'{cat}/{pkg}/{pkg}-1.0.0.ebuild'
    ebuild_path.parent.mkdir(parents=True)
    ebuild_path.write_text('SHA="1234567"\n', encoding='utf-8')
    mock_settings.sha_sources = {}
    mock_settings.auto_update_flag = True
    mock_settings.keep_old = {cp: True}
    mock_settings.git_flag = True
    mocker.patch('livecheck.main.get_old_sha', return_value='1234567')
    mocker.patch('livecheck.main.replace_date_in_ebuild', side_effect=lambda v, _, __: v)
    mocker.patch('livecheck.main.remove_leading_zeros', side_effect=lambda v: v)
    mocker.patch('livecheck.main.compare_versions', return_value=True)
    mocker.patch('livecheck.main.catpkg_catpkgsplit', return_value=(cp, cat, pkg, last_version))
    mocker.patch('livecheck.main.catpkgsplit2', return_value=(cat, pkg, last_version, 'r0'))
    mocker.patch('livecheck.main.str_version', side_effect=lambda v, _: v)
    mocker.patch('livecheck.main.digest_ebuild', return_value=True)
    mocker.patch('livecheck.main.get_fetch_map', new_callable=mocker.AsyncMock, return_value={})
    mocker.patch('livecheck.main.is_sha', return_value=True)
    mocker.patch('livecheck.main.process_submodules', side_effect=lambda *a, **_: a[1])
    mocker.patch('livecheck.main.execute_hooks')
    mock_anyio_path_instance = mocker.AsyncMock()
    mock_anyio_path_instance.read_text = mocker.AsyncMock(return_value='SHA="1234567"\n')
    mock_anyio_path_instance.write_text = mocker.AsyncMock()
    mocker.patch('livecheck.main.AnyioPath', return_value=mock_anyio_path_instance)
    mock_write = mock_anyio_path_instance.write_text
    mocker.patch('livecheck.main.get_aux',
                 new_callable=mocker.AsyncMock,
                 return_value=['https://homepage'])
    _patch_main_resolved_executables(mocker)
    mock_async_proc = mocker.AsyncMock()
    mock_async_proc.wait = mocker.AsyncMock(return_value=0)
    mocker.patch('livecheck.main.asyncio.create_subprocess_exec', return_value=mock_async_proc)
    await do_main(cat=cat,
                  ebuild_version=ebuild_version,
                  hash_date=hash_date,
                  hook_dir=hook_dir,
                  last_version=last_version,
                  pkg=pkg,
                  search_dir=search_dir,
                  settings=mock_settings,
                  top_hash=top_hash,
                  url=url)
    mock_write.assert_called_once_with('abcdef1', encoding='utf-8')


@pytest.mark.asyncio
async def test_do_main_keep_old_true_git_flag_true_rename_failure(mocker: MockerFixture,
                                                                  tmp_path: Path,
                                                                  mock_settings: Mock) -> None:
    cat = 'cat'
    pkg = 'pkg'
    ebuild_version = '1.0.0'
    last_version = '1.0.1'
    top_hash = 'abcdef1'
    hash_date = ''
    url = 'https://example.com'
    hook_dir = None
    search_dir = tmp_path
    cp = f'{cat}/{pkg}'
    ebuild_path = tmp_path / f'{cat}/{pkg}/{pkg}-1.0.0.ebuild'
    ebuild_path.parent.mkdir(parents=True)
    ebuild_path.write_text('SHA="1234567"\n', encoding='utf-8')
    mock_settings.sha_sources = {}
    mock_settings.auto_update_flag = True
    mock_settings.keep_old = {cp: True}
    mock_settings.git_flag = True
    mocker.patch('livecheck.main.get_old_sha', return_value='1234567')
    mocker.patch('livecheck.main.replace_date_in_ebuild', side_effect=lambda v, _, __: v)
    mocker.patch('livecheck.main.remove_leading_zeros', side_effect=lambda v: v)
    mocker.patch('livecheck.main.compare_versions', return_value=True)
    mocker.patch('livecheck.main.catpkg_catpkgsplit', return_value=(cp, cat, pkg, last_version))
    mocker.patch('livecheck.main.catpkgsplit2', return_value=(cat, pkg, last_version, 'r0'))
    mocker.patch('livecheck.main.str_version', side_effect=lambda v, _: v)
    mocker.patch('livecheck.main.digest_ebuild', return_value=True)
    mocker.patch('livecheck.main.get_fetch_map', new_callable=mocker.AsyncMock, return_value={})
    mocker.patch('livecheck.main.is_sha', return_value=True)
    mocker.patch('livecheck.main.process_submodules', side_effect=lambda *a, **_: a[1])
    mocker.patch('livecheck.main.execute_hooks')
    mock_anyio_path_instance = mocker.AsyncMock()
    mock_anyio_path_instance.read_text = mocker.AsyncMock(return_value='SHA="1234567"\n')
    mock_anyio_path_instance.write_text = mocker.AsyncMock()
    mocker.patch('livecheck.main.AnyioPath', return_value=mock_anyio_path_instance)
    mock_log = mocker.patch('livecheck.main.log')
    mocker.patch('livecheck.main.get_aux',
                 new_callable=mocker.AsyncMock,
                 return_value=['https://homepage'])
    _patch_main_resolved_executables(mocker)
    mocker.patch('livecheck.main.asyncio.create_subprocess_exec',
                 side_effect=OSError('Git command failed'))
    with pytest.raises(UpdateError):
        await do_main(cat=cat,
                      ebuild_version=ebuild_version,
                      hash_date=hash_date,
                      hook_dir=hook_dir,
                      last_version=last_version,
                      pkg=pkg,
                      search_dir=search_dir,
                      settings=mock_settings,
                      top_hash=top_hash,
                      url=url)
    mock_log.exception.assert_called_once_with('Error moving `%s` to `%s`.', mocker.ANY, mocker.ANY)


@pytest.mark.asyncio
async def test_do_main_keep_old_true_git_flag_true_write_text_failure(mocker: MockerFixture,
                                                                      tmp_path: Path,
                                                                      mock_settings: Mock) -> None:
    cat = 'cat'
    pkg = 'pkg'
    ebuild_version = '1.0.0'
    last_version = '1.0.1'
    top_hash = 'abcdef1'
    hash_date = ''
    url = 'https://example.com'
    hook_dir = None
    search_dir = tmp_path
    cp = f'{cat}/{pkg}'
    ebuild_path = tmp_path / f'{cat}/{pkg}/{pkg}-1.0.0.ebuild'
    ebuild_path.parent.mkdir(parents=True)
    ebuild_path.write_text('SHA="1234567"\n', encoding='utf-8')
    mock_settings.sha_sources = {}
    mock_settings.auto_update_flag = True
    mock_settings.keep_old = {cp: True}
    mock_settings.git_flag = True
    mocker.patch('livecheck.main.get_old_sha', return_value='1234567')
    mocker.patch('livecheck.main.replace_date_in_ebuild', side_effect=lambda v, _, __: v)
    mocker.patch('livecheck.main.remove_leading_zeros', side_effect=lambda v: v)
    mocker.patch('livecheck.main.compare_versions', return_value=True)
    mocker.patch('livecheck.main.catpkg_catpkgsplit', return_value=(cp, cat, pkg, last_version))
    mocker.patch('livecheck.main.catpkgsplit2', return_value=(cat, pkg, last_version, 'r0'))
    mocker.patch('livecheck.main.str_version', side_effect=lambda v, _: v)
    mocker.patch('livecheck.main.digest_ebuild', return_value=True)
    mocker.patch('livecheck.main.get_fetch_map', new_callable=mocker.AsyncMock, return_value={})
    mocker.patch('livecheck.main.is_sha', return_value=True)
    mocker.patch('livecheck.main.process_submodules', side_effect=lambda *a, **_: a[1])
    mocker.patch('livecheck.main.execute_hooks')
    mock_anyio_path_instance = mocker.AsyncMock()
    mock_anyio_path_instance.read_text = mocker.AsyncMock(return_value='SHA="1234567"\n')
    mock_anyio_path_instance.write_text = mocker.AsyncMock()
    mocker.patch('livecheck.main.AnyioPath', return_value=mock_anyio_path_instance)
    mock_log = mocker.patch('livecheck.main.log')
    mock_anyio_path_instance.write_text = mocker.AsyncMock(side_effect=[OSError, None])
    mocker.patch('livecheck.main.get_aux',
                 new_callable=mocker.AsyncMock,
                 return_value=['https://homepage'])
    _patch_main_resolved_executables(mocker)
    mock_async_proc = mocker.AsyncMock()
    mock_async_proc.wait = mocker.AsyncMock(return_value=0)
    mock_exec = mocker.patch('livecheck.main.asyncio.create_subprocess_exec',
                             return_value=mock_async_proc)
    with pytest.raises(UpdateError):
        await do_main(cat=cat,
                      ebuild_version=ebuild_version,
                      hash_date=hash_date,
                      hook_dir=hook_dir,
                      last_version=last_version,
                      pkg=pkg,
                      search_dir=search_dir,
                      settings=mock_settings,
                      top_hash=top_hash,
                      url=url)
    mock_log.exception.assert_called_once_with('Error writing `%s`.', mocker.ANY)
    new_filename = str(ebuild_path.parent / f'{pkg}-{last_version}.ebuild')
    mock_exec.assert_any_call('/fake/bin/git', 'mv', new_filename, str(ebuild_path))
    mock_exec.assert_any_call('/fake/bin/git', 'checkout', str(tmp_path / cp / 'Manifest'))
    mock_anyio_path_instance.write_text.assert_awaited_with('SHA="1234567"\n', encoding='utf-8')


@pytest.mark.asyncio
async def test_do_main_pkgdev_commit_raises_called_process_error(mocker: MockerFixture,
                                                                 tmp_path: Path,
                                                                 mock_settings: Mock) -> None:
    cat = 'cat'
    pkg = 'pkg'
    ebuild_version = '1.0.0'
    last_version = '1.0.1'
    top_hash = 'abcdef1'
    hash_date = ''
    url = 'https://example.com'
    hook_dir = None
    search_dir = tmp_path
    cp = f'{cat}/{pkg}'
    ebuild_path = tmp_path / f'{cat}/{pkg}/{pkg}-1.0.0.ebuild'
    ebuild_path.parent.mkdir(parents=True)
    ebuild_path.write_text('SHA="1234567"\n', encoding='utf-8')
    mock_settings.sha_sources = {}
    mock_settings.auto_update_flag = True
    mock_settings.git_flag = True
    mocker.patch('livecheck.main.get_old_sha', return_value='1234567')
    mocker.patch('livecheck.main.replace_date_in_ebuild', side_effect=lambda v, _, __: v)
    mocker.patch('livecheck.main.remove_leading_zeros', side_effect=lambda v: v)
    mocker.patch('livecheck.main.compare_versions', return_value=True)
    mocker.patch('livecheck.main.catpkg_catpkgsplit', return_value=(cp, cat, pkg, last_version))
    mocker.patch('livecheck.main.catpkgsplit2', return_value=(cat, pkg, last_version, 'r0'))
    mocker.patch('livecheck.main.str_version', side_effect=lambda v, _: v)
    mocker.patch('livecheck.main.digest_ebuild', return_value=True)
    mocker.patch('livecheck.main.get_fetch_map', new_callable=mocker.AsyncMock, return_value={})
    mocker.patch('livecheck.main.is_sha', return_value=True)
    mocker.patch('livecheck.main.process_submodules', side_effect=lambda *a, **_: a[1])
    mocker.patch('livecheck.main.execute_hooks')
    mock_anyio_path_instance = mocker.AsyncMock()
    mock_anyio_path_instance.read_text = mocker.AsyncMock(return_value='SHA="1234567"\n')
    mock_anyio_path_instance.write_text = mocker.AsyncMock()
    mocker.patch('livecheck.main.AnyioPath', return_value=mock_anyio_path_instance)
    mocker.patch('livecheck.main.get_aux',
                 new_callable=mocker.AsyncMock,
                 return_value=['https://homepage'])
    _patch_main_resolved_executables(mocker)

    def fake_create_subprocess(*args: Any, **kwargs: Any) -> Any:
        exe = str(args[0]).rsplit('/', maxsplit=1)[-1]
        if exe == 'pkgdev' and len(args) > 1 and args[1] == 'commit':
            msg = 'pkgdev commit failed'
            raise OSError(msg)
        mock_proc = mocker.AsyncMock()
        mock_proc.wait = mocker.AsyncMock(return_value=0)
        return mock_proc

    mocker.patch('livecheck.main.asyncio.create_subprocess_exec',
                 side_effect=fake_create_subprocess)
    mock_log = mocker.patch('livecheck.main.log')
    await do_main(cat=cat,
                  ebuild_version=ebuild_version,
                  hash_date=hash_date,
                  hook_dir=hook_dir,
                  last_version=last_version,
                  pkg=pkg,
                  search_dir=search_dir,
                  settings=mock_settings,
                  top_hash=top_hash,
                  url=url)
    mock_log.exception.assert_any_call('Error committing %s.', mocker.ANY)


@pytest.mark.asyncio
@pytest.mark.parametrize(('keep_old_flag', 'last_version', 'returncode', 'expected_args'), [
    (False, '1.0.0', 0, ('commit', '-m', 'cat/pkg: add 1.0.0-r1, drop 1.0.0')),
    (True, '1.0.0', 0, ('commit', '-m', 'cat/pkg: add 1.0.0-r1')),
    (False, '1.0.1', 0, ('commit',)),
    (False, '1.0.1', 1, ('commit',)),
])
async def test_do_main_pkgdev_commit_message(mocker: MockerFixture, tmp_path: Path,
                                             mock_settings: Mock, keep_old_flag: bool,
                                             last_version: str, returncode: int,
                                             expected_args: tuple[str, ...]) -> None:
    ebuild_path = tmp_path / 'cat/pkg/pkg-1.0.0.ebuild'
    ebuild_path.parent.mkdir(parents=True)
    ebuild_path.write_text('SHA="1234567"\n', encoding='utf-8')
    mock_settings.auto_update_flag = True
    mock_settings.git_flag = True
    mock_settings.keep_old_flag = keep_old_flag
    mocker.patch('livecheck.main.get_old_sha', return_value='1234567')
    mocker.patch('livecheck.main.digest_ebuild', return_value=True)
    mocker.patch('livecheck.main.get_fetch_map', new_callable=mocker.AsyncMock, return_value={})
    mocker.patch('livecheck.main.is_sha', return_value=True)
    mocker.patch('livecheck.main.process_submodules', side_effect=lambda *a, **_: a[1])
    mocker.patch('livecheck.main.execute_hooks')
    _patch_main_resolved_executables(mocker)
    calls: list[tuple[tuple[Any, ...], dict[str, Any]]] = []

    def fake_create_subprocess(*args: Any, **kwargs: Any) -> Any:
        calls.append((args, kwargs))
        mock_proc = mocker.AsyncMock()
        mock_proc.wait = mocker.AsyncMock(
            return_value=returncode if str(args[0]).endswith('/pkgdev') else 0)
        return mock_proc

    mocker.patch('livecheck.main.asyncio.create_subprocess_exec',
                 side_effect=fake_create_subprocess)
    mock_log = mocker.patch('livecheck.main.log')
    await do_main(cat='cat',
                  ebuild_version='1.0.0',
                  hash_date='',
                  hook_dir=None,
                  last_version=last_version,
                  pkg='pkg',
                  search_dir=tmp_path,
                  settings=mock_settings,
                  top_hash='abcdef1',
                  url='https://example.com')
    pkgdev_calls = [(args[1:], kwargs) for args, kwargs in calls
                    if str(args[0]).endswith('/pkgdev')]
    assert pkgdev_calls == [(expected_args, {'cwd': str(tmp_path / 'cat/pkg')})]
    error_call = mocker.call('Error committing `%s`.', mocker.ANY)
    assert (error_call in mock_log.error.call_args_list) == (returncode != 0)


@pytest.mark.asyncio
async def test_do_main_digest_ebuild_returns_false(mocker: MockerFixture, tmp_path: Path,
                                                   mock_settings: Mock) -> None:
    cat = 'cat'
    pkg = 'pkg'
    ebuild_version = '1.0.0'
    last_version = '1.0.1'
    top_hash = 'abcdef1'
    hash_date = ''
    url = 'https://example.com'
    hook_dir = None
    search_dir = tmp_path
    cp = f'{cat}/{pkg}'
    ebuild_path = tmp_path / f'{cat}/{pkg}/{pkg}-1.0.0.ebuild'
    ebuild_path.parent.mkdir(parents=True)
    ebuild_path.write_text('SHA="1234567"\n', encoding='utf-8')
    mock_settings.sha_sources = {}
    mock_settings.auto_update_flag = True
    mocker.patch('livecheck.main.get_old_sha', return_value='1234567')
    mocker.patch('livecheck.main.replace_date_in_ebuild', side_effect=lambda v, _, __: v)
    mocker.patch('livecheck.main.remove_leading_zeros', side_effect=lambda v: v)
    mocker.patch('livecheck.main.compare_versions', return_value=True)
    mocker.patch('livecheck.main.catpkg_catpkgsplit', return_value=(cp, cat, pkg, last_version))
    mocker.patch('livecheck.main.catpkgsplit2', return_value=(cat, pkg, last_version, 'r0'))
    mocker.patch('livecheck.main.str_version', side_effect=lambda v, _: v)
    # digest_ebuild returns False
    mock_digest = mocker.patch('livecheck.main.digest_ebuild', return_value=False)
    mocker.patch('livecheck.main.get_fetch_map', new_callable=mocker.AsyncMock, return_value={})
    mocker.patch('livecheck.main.is_sha', return_value=True)
    mocker.patch('livecheck.main.process_submodules', side_effect=lambda *a, **_: a[1])
    mocker.patch('livecheck.main.execute_hooks')
    mock_anyio_path_instance = mocker.AsyncMock()
    mock_anyio_path_instance.read_text = mocker.AsyncMock(return_value='SHA="1234567"\n')
    mock_anyio_path_instance.write_text = mocker.AsyncMock()
    mocker.patch('livecheck.main.AnyioPath', return_value=mock_anyio_path_instance)
    mock_write = mock_anyio_path_instance.write_text
    mocker.patch('livecheck.main.get_aux',
                 new_callable=mocker.AsyncMock,
                 return_value=['https://homepage'])
    mock_async_proc = mocker.AsyncMock()
    mock_async_proc.wait = mocker.AsyncMock(return_value=0)
    mocker.patch('livecheck.main.asyncio.create_subprocess_exec', return_value=mock_async_proc)
    with pytest.raises(UpdateError):
        await do_main(cat=cat,
                      ebuild_version=ebuild_version,
                      hash_date=hash_date,
                      hook_dir=hook_dir,
                      last_version=last_version,
                      pkg=pkg,
                      search_dir=search_dir,
                      settings=mock_settings,
                      top_hash=top_hash,
                      url=url)
    mock_digest.assert_called()
    assert mock_write.call_args_list == [
        mocker.call('abcdef1', encoding='utf-8'),
        mocker.call('SHA="1234567"\n', encoding='utf-8')
    ]


@pytest.mark.asyncio
async def test_do_main_digest_failure_with_git_flag_runs_git_commands(mocker: MockerFixture,
                                                                      tmp_path: Path,
                                                                      mock_settings: Mock) -> None:
    """Digest failure with keep_old+git_flag triggers git mv + git checkout Manifest."""
    cat = 'cat'
    pkg = 'pkg'
    ebuild_version = '1.0.0'
    last_version = '1.0.1'
    cp = f'{cat}/{pkg}'
    ebuild_path = tmp_path / f'{cat}/{pkg}/{pkg}-1.0.0.ebuild'
    ebuild_path.parent.mkdir(parents=True)
    ebuild_path.write_text('SHA="1234567"\n', encoding='utf-8')
    mock_settings.auto_update_flag = True
    mock_settings.git_flag = True
    mock_settings.keep_old = {cp: True}
    _patch_main_resolved_executables(mocker)
    mocker.patch('livecheck.main.get_old_sha', return_value='1234567')
    mocker.patch('livecheck.main.replace_date_in_ebuild', side_effect=lambda v, _, __: v)
    mocker.patch('livecheck.main.remove_leading_zeros', side_effect=lambda v: v)
    mocker.patch('livecheck.main.compare_versions', return_value=True)
    mocker.patch('livecheck.main.catpkg_catpkgsplit', return_value=(cp, cat, pkg, last_version))
    mocker.patch('livecheck.main.catpkgsplit2', return_value=(cat, pkg, last_version, 'r0'))
    mocker.patch('livecheck.main.str_version', side_effect=lambda v, _: v)
    mocker.patch('livecheck.main.digest_ebuild', return_value=False)
    mocker.patch('livecheck.main.get_fetch_map', new_callable=mocker.AsyncMock, return_value={})
    mocker.patch('livecheck.main.is_sha', return_value=True)
    mocker.patch('livecheck.main.process_submodules', side_effect=lambda *a, **_: a[1])
    mocker.patch('livecheck.main.execute_hooks')
    mock_anyio = mocker.AsyncMock()
    mock_anyio.read_text = mocker.AsyncMock(return_value='SHA="1234567"\n')
    mock_anyio.write_text = mocker.AsyncMock()
    mocker.patch('livecheck.main.AnyioPath', return_value=mock_anyio)
    mocker.patch('livecheck.main.get_aux',
                 new_callable=mocker.AsyncMock,
                 return_value=['https://homepage'])
    mock_proc = mocker.AsyncMock()
    mock_proc.wait = mocker.AsyncMock(return_value=0)
    mock_exec = mocker.patch('livecheck.main.asyncio.create_subprocess_exec',
                             return_value=mock_proc)
    with pytest.raises(UpdateError):
        await do_main(cat=cat,
                      ebuild_version=ebuild_version,
                      hash_date='',
                      hook_dir=None,
                      last_version=last_version,
                      pkg=pkg,
                      search_dir=tmp_path,
                      settings=mock_settings,
                      top_hash='abcdef1',
                      url='https://example.com')
    exec_calls = [call.args for call in mock_exec.call_args_list]
    new_filename = str(tmp_path / cp / f'{pkg}-{last_version}.ebuild')
    manifest_path = str(tmp_path / cp / 'Manifest')
    assert ('/fake/bin/git', 'mv', new_filename, str(ebuild_path)) in exec_calls
    assert ('/fake/bin/git', 'checkout', manifest_path) in exec_calls


@pytest.mark.asyncio
async def test_do_main_digest_failure_without_keep_old_unlinks(mocker: MockerFixture,
                                                               tmp_path: Path,
                                                               mock_settings: Mock) -> None:
    """Digest failure with keep_old_flag=True (so default is False) unlinks the new file."""
    cat = 'cat'
    pkg = 'pkg'
    ebuild_version = '1.0.0'
    last_version = '1.0.1'
    cp = f'{cat}/{pkg}'
    ebuild_path = tmp_path / f'{cat}/{pkg}/{pkg}-1.0.0.ebuild'
    ebuild_path.parent.mkdir(parents=True)
    ebuild_path.write_text('SHA="1234567"\n', encoding='utf-8')
    mock_settings.auto_update_flag = True
    mock_settings.keep_old_flag = True
    mock_settings.keep_old = {}
    mocker.patch('livecheck.main.get_old_sha', return_value='1234567')
    mocker.patch('livecheck.main.replace_date_in_ebuild', side_effect=lambda v, _, __: v)
    mocker.patch('livecheck.main.remove_leading_zeros', side_effect=lambda v: v)
    mocker.patch('livecheck.main.compare_versions', return_value=True)
    mocker.patch('livecheck.main.catpkg_catpkgsplit', return_value=(cp, cat, pkg, last_version))
    mocker.patch('livecheck.main.catpkgsplit2', return_value=(cat, pkg, last_version, 'r0'))
    mocker.patch('livecheck.main.str_version', side_effect=lambda v, _: v)
    mocker.patch('livecheck.main.digest_ebuild', return_value=False)
    mocker.patch('livecheck.main.get_fetch_map', new_callable=mocker.AsyncMock, return_value={})
    mocker.patch('livecheck.main.is_sha', return_value=True)
    mocker.patch('livecheck.main.process_submodules', side_effect=lambda *a, **_: a[1])
    mocker.patch('livecheck.main.execute_hooks')
    mock_anyio = mocker.AsyncMock()
    mock_anyio.read_text = mocker.AsyncMock(return_value='SHA="1234567"\n')
    mock_anyio.write_text = mocker.AsyncMock()
    mock_anyio.unlink = mocker.AsyncMock()
    mocker.patch('livecheck.main.AnyioPath', return_value=mock_anyio)
    mocker.patch('livecheck.main.get_aux',
                 new_callable=mocker.AsyncMock,
                 return_value=['https://homepage'])
    with pytest.raises(UpdateError):
        await do_main(cat=cat,
                      ebuild_version=ebuild_version,
                      hash_date='',
                      hook_dir=None,
                      last_version=last_version,
                      pkg=pkg,
                      search_dir=tmp_path,
                      settings=mock_settings,
                      top_hash='abcdef1',
                      url='https://example.com')
    mock_anyio.unlink.assert_awaited_with(missing_ok=True)


@pytest.mark.asyncio
async def test_do_main_digest_failure_recovery_logs_oserror(mocker: MockerFixture, tmp_path: Path,
                                                            mock_settings: Mock) -> None:
    """If recovery itself raises OSError, log.exception is called."""
    cat = 'cat'
    pkg = 'pkg'
    ebuild_version = '1.0.0'
    last_version = '1.0.1'
    cp = f'{cat}/{pkg}'
    ebuild_path = tmp_path / f'{cat}/{pkg}/{pkg}-1.0.0.ebuild'
    ebuild_path.parent.mkdir(parents=True)
    ebuild_path.write_text('SHA="1234567"\n', encoding='utf-8')
    mock_settings.auto_update_flag = True
    mock_settings.keep_old = {cp: True}
    mocker.patch('livecheck.main.get_old_sha', return_value='1234567')
    mocker.patch('livecheck.main.replace_date_in_ebuild', side_effect=lambda v, _, __: v)
    mocker.patch('livecheck.main.remove_leading_zeros', side_effect=lambda v: v)
    mocker.patch('livecheck.main.compare_versions', return_value=True)
    mocker.patch('livecheck.main.catpkg_catpkgsplit', return_value=(cp, cat, pkg, last_version))
    mocker.patch('livecheck.main.catpkgsplit2', return_value=(cat, pkg, last_version, 'r0'))
    mocker.patch('livecheck.main.str_version', side_effect=lambda v, _: v)
    mocker.patch('livecheck.main.digest_ebuild', return_value=False)
    mocker.patch('livecheck.main.get_fetch_map', new_callable=mocker.AsyncMock, return_value={})
    mocker.patch('livecheck.main.is_sha', return_value=True)
    mocker.patch('livecheck.main.process_submodules', side_effect=lambda *a, **_: a[1])
    mocker.patch('livecheck.main.execute_hooks')
    mock_anyio = mocker.AsyncMock()
    mock_anyio.read_text = mocker.AsyncMock(return_value='SHA="1234567"\n')
    mock_anyio.write_text = mocker.AsyncMock()
    mock_anyio.rename = mocker.AsyncMock(side_effect=OSError('disk full'))
    mocker.patch('livecheck.main.AnyioPath', return_value=mock_anyio)
    mocker.patch('livecheck.main.get_aux',
                 new_callable=mocker.AsyncMock,
                 return_value=['https://homepage'])
    mock_log = mocker.patch('livecheck.main.log')
    with pytest.raises(UpdateError):
        await do_main(cat=cat,
                      ebuild_version=ebuild_version,
                      hash_date='',
                      hook_dir=None,
                      last_version=last_version,
                      pkg=pkg,
                      search_dir=tmp_path,
                      settings=mock_settings,
                      top_hash='abcdef1',
                      url='https://example.com')
    assert any('Error recovering' in str(call) for call in mock_log.exception.call_args_list)


@pytest.mark.asyncio
async def test_resolved_executable_raises_when_missing(mocker: MockerFixture, mock_settings: Mock,
                                                       tmp_path: Path) -> None:
    """If `which()` returns None during recovery, the FileNotFoundError is caught and logged."""
    cat = 'cat'
    pkg = 'pkg'
    ebuild_version = '1.0.0'
    last_version = '1.0.1'
    cp = f'{cat}/{pkg}'
    ebuild_path = tmp_path / f'{cat}/{pkg}/{pkg}-1.0.0.ebuild'
    ebuild_path.parent.mkdir(parents=True)
    ebuild_path.write_text('SHA="1234567"\n', encoding='utf-8')
    mock_settings.auto_update_flag = True
    mock_settings.git_flag = True
    mock_settings.keep_old = {cp: True}
    mocker.patch('livecheck.main.which', return_value=None)
    mocker.patch('livecheck.main.get_old_sha', return_value='1234567')
    mocker.patch('livecheck.main.replace_date_in_ebuild', side_effect=lambda v, _, __: v)
    mocker.patch('livecheck.main.remove_leading_zeros', side_effect=lambda v: v)
    mocker.patch('livecheck.main.compare_versions', return_value=True)
    mocker.patch('livecheck.main.catpkg_catpkgsplit', return_value=(cp, cat, pkg, last_version))
    mocker.patch('livecheck.main.catpkgsplit2', return_value=(cat, pkg, last_version, 'r0'))
    mocker.patch('livecheck.main.str_version', side_effect=lambda v, _: v)
    mocker.patch('livecheck.main.digest_ebuild', return_value=False)
    mocker.patch('livecheck.main.get_fetch_map', new_callable=mocker.AsyncMock, return_value={})
    mocker.patch('livecheck.main.is_sha', return_value=True)
    mocker.patch('livecheck.main.process_submodules', side_effect=lambda *a, **_: a[1])
    mocker.patch('livecheck.main.execute_hooks')
    mock_anyio = mocker.AsyncMock()
    mock_anyio.read_text = mocker.AsyncMock(return_value='SHA="1234567"\n')
    mock_anyio.write_text = mocker.AsyncMock()
    mocker.patch('livecheck.main.AnyioPath', return_value=mock_anyio)
    mocker.patch('livecheck.main.get_aux',
                 new_callable=mocker.AsyncMock,
                 return_value=['https://homepage'])
    mock_log = mocker.patch('livecheck.main.log')
    with pytest.raises(UpdateError):
        await do_main(cat=cat,
                      ebuild_version=ebuild_version,
                      hash_date='',
                      hook_dir=None,
                      last_version=last_version,
                      pkg=pkg,
                      search_dir=tmp_path,
                      settings=mock_settings,
                      top_hash='abcdef1',
                      url='https://example.com')
    mock_log.exception.assert_called()


@pytest.mark.asyncio
@pytest.mark.parametrize(('ecosystem', 'extra_kwargs'), [('gomodule', {
    'ignore_errors': True
}), ('crates', {})])
async def test_do_main_dependency_archive_packages(mocker: MockerFixture, tmp_path: Path,
                                                   mock_settings: Mock, ecosystem: str,
                                                   extra_kwargs: dict[str, bool]) -> None:
    cat = 'cat'
    pkg = 'pkg'
    ebuild_version = '1.0.0'
    last_version = '1.0.1'
    top_hash = 'abcdef1'
    hash_date = ''
    url = 'https://example.com'
    hook_dir = None
    search_dir = tmp_path
    cp = f'{cat}/{pkg}'
    ebuild_path = tmp_path / f'{cat}/{pkg}/{pkg}-1.0.0.ebuild'
    ebuild_path.parent.mkdir(parents=True)
    ebuild_path.write_text('SHA="1234567"\n', encoding='utf-8')
    mock_settings.auto_update_flag = True
    mock_settings.gomodule_ignore_errors = {cp: True}
    setattr(mock_settings, f'{ecosystem}_packages', {cp: True})
    mocker.patch('livecheck.main.get_old_sha', return_value='1234567')
    mocker.patch('livecheck.main.replace_date_in_ebuild', side_effect=lambda v, _, __: v)
    mocker.patch('livecheck.main.remove_leading_zeros', side_effect=lambda v: v)
    mocker.patch('livecheck.main.compare_versions', return_value=True)
    mocker.patch('livecheck.main.catpkg_catpkgsplit', return_value=(cp, cat, pkg, last_version))
    mocker.patch('livecheck.main.catpkgsplit2', return_value=(cat, pkg, last_version, 'r0'))
    mocker.patch('livecheck.main.str_version', side_effect=lambda v, _: v)
    mocker.patch('livecheck.main.digest_ebuild', return_value=True)
    mocker.patch('livecheck.main.get_fetch_map', new_callable=mocker.AsyncMock, return_value={})
    mocker.patch('livecheck.main.is_sha', return_value=True)
    mocker.patch('livecheck.main.process_submodules', side_effect=lambda *a, **_: a[1])
    mocker.patch('livecheck.main.execute_hooks')
    mock_anyio_path_instance = mocker.AsyncMock()
    mock_anyio_path_instance.read_text = mocker.AsyncMock(return_value='SHA="1234567"\n')
    mock_anyio_path_instance.write_text = mocker.AsyncMock()
    mocker.patch('livecheck.main.AnyioPath', return_value=mock_anyio_path_instance)
    mock_write = mock_anyio_path_instance.write_text
    mocker.patch('livecheck.main.get_aux',
                 new_callable=mocker.AsyncMock,
                 return_value=['https://homepage'])
    mock_async_proc = mocker.AsyncMock()
    mock_async_proc.wait = mocker.AsyncMock(return_value=0)
    mocker.patch('livecheck.main.asyncio.create_subprocess_exec', return_value=mock_async_proc)
    mocker.patch(f'livecheck.main.check_{ecosystem}_requirements', return_value=True)
    mock_update_gomodule_ebuild = mocker.patch(f'livecheck.main.update_{ecosystem}_ebuild')
    await do_main(cat=cat,
                  ebuild_version=ebuild_version,
                  hash_date=hash_date,
                  hook_dir=hook_dir,
                  last_version=last_version,
                  pkg=pkg,
                  search_dir=search_dir,
                  settings=mock_settings,
                  top_hash=top_hash,
                  url=url)
    mock_update_gomodule_ebuild.assert_called_once_with(
        f'{search_dir}/{cat}/{pkg}/{pkg}-{last_version}.ebuild',
        mocker.ANY, {},
        archive_mode='version',
        dist_settings=mocker.ANY,
        previous_digest=None,
        **extra_kwargs)
    mock_write.assert_called_once_with('abcdef1', encoding='utf-8')


@pytest.mark.asyncio
async def test_do_main_nodejs_packages(mocker: MockerFixture, tmp_path: Path,
                                       mock_settings: Mock) -> None:
    cat = 'cat'
    pkg = 'pkg'
    ebuild_version = '1.0.0'
    last_version = '1.0.1'
    top_hash = 'abcdef1'
    hash_date = ''
    url = 'https://example.com'
    hook_dir = None
    search_dir = tmp_path
    cp = f'{cat}/{pkg}'
    ebuild_path = tmp_path / f'{cat}/{pkg}/{pkg}-1.0.0.ebuild'
    ebuild_path.parent.mkdir(parents=True)
    ebuild_path.write_text('SHA="1234567"\n', encoding='utf-8')
    mock_settings.auto_update_flag = True
    mock_settings.nodejs_packages = {cp}
    mocker.patch('livecheck.main.get_old_sha', return_value='1234567')
    mocker.patch('livecheck.main.replace_date_in_ebuild', side_effect=lambda v, _, __: v)
    mocker.patch('livecheck.main.remove_leading_zeros', side_effect=lambda v: v)
    mocker.patch('livecheck.main.compare_versions', return_value=True)
    mocker.patch('livecheck.main.catpkg_catpkgsplit', return_value=(cp, cat, pkg, last_version))
    mocker.patch('livecheck.main.catpkgsplit2', return_value=(cat, pkg, last_version, 'r0'))
    mocker.patch('livecheck.main.str_version', side_effect=lambda v, _: v)
    mocker.patch('livecheck.main.digest_ebuild', return_value=True)
    mocker.patch('livecheck.main.get_fetch_map', new_callable=mocker.AsyncMock, return_value={})
    mocker.patch('livecheck.main.is_sha', return_value=True)
    mocker.patch('livecheck.main.process_submodules', side_effect=lambda *a, **_: a[1])
    mocker.patch('livecheck.main.execute_hooks')
    mock_anyio_path_instance = mocker.AsyncMock()
    mock_anyio_path_instance.read_text = mocker.AsyncMock(return_value='SHA="1234567"\n')
    mock_anyio_path_instance.write_text = mocker.AsyncMock()
    mocker.patch('livecheck.main.AnyioPath', return_value=mock_anyio_path_instance)
    mock_write = mock_anyio_path_instance.write_text
    mocker.patch('livecheck.main.get_aux',
                 new_callable=mocker.AsyncMock,
                 return_value=['https://homepage'])
    mock_async_proc = mocker.AsyncMock()
    mock_async_proc.wait = mocker.AsyncMock(return_value=0)
    mocker.patch('livecheck.main.asyncio.create_subprocess_exec', return_value=mock_async_proc)
    mocker.patch('livecheck.main.check_nodejs_requirements', return_value=True)
    mock_update_nodejs_ebuild = mocker.patch('livecheck.main.update_nodejs_ebuild')
    await do_main(cat=cat,
                  ebuild_version=ebuild_version,
                  hash_date=hash_date,
                  hook_dir=hook_dir,
                  last_version=last_version,
                  pkg=pkg,
                  search_dir=search_dir,
                  settings=mock_settings,
                  top_hash=top_hash,
                  url=url)
    mock_update_nodejs_ebuild.assert_called_once_with(
        f'{search_dir}/{cat}/{pkg}/{pkg}-{last_version}.ebuild',
        mocker.ANY, {},
        'npm',
        archive_mode=mocker.ANY,
        dist_settings=mocker.ANY,
        omit_dev=mocker.ANY,
        previous_digest=None,
        workspaces=mocker.ANY)
    mock_write.assert_called_once_with('abcdef1', encoding='utf-8')


@pytest.mark.parametrize(('manifest', 'source', 'last_version', 'force_upload', 'regenerated'), [
    (b'DIST pkg-1.0.0-node_modules.tar.xz 10 BLAKE2B aa SHA512 bb\n', 'pkg-1.0.0.tar.gz', '', False,
     False),
    (b'DIST pkg-1.0.0-node_modules.tar.xz 10 BLAKE2B aa SHA512 bb\n', 'pkg-1.0.0.tar.gz', '', True,
     True),
    (b'DIST pkg-1.0.0.tar.gz 10 BLAKE2B aa SHA512 bb\n', 'pkg-1.0.0.tar.gz', '', False, True),
    (b'DIST pkg-node_modules.tar.xz 10 BLAKE2B aa SHA512 bb\n', 'pkg.tar.gz', '', False, False),
    (b'DIST pkg-node_modules.tar.xz 10 BLAKE2B aa SHA512 bb\n', 'pkg.tar.gz', '1.1.0', False, True),
    (b'DIST pkg-1.0.0.AppImage 10 BLAKE2B aa SHA512 bb\n', 'pkg-1.0.0.AppImage', '', False, True),
    (b'DIST other-1.0.0-node_modules.tar.xz 10 BLAKE2B aa SHA512 bb\n', 'pkg-1.0.0.tar.gz', '',
     False, True),
])
@pytest.mark.asyncio
async def test_do_main_revision_retains_recorded_archive(mocker: MockerFixture, tmp_path: Path,
                                                         mock_settings: Mock,
                                                         caplog: LogCaptureFixture, manifest: bytes,
                                                         source: str, last_version: str,
                                                         force_upload: bool,
                                                         regenerated: bool) -> None:
    cat = 'cat'
    pkg = 'pkg'
    cp = f'{cat}/{pkg}'
    ebuild_path = tmp_path / f'{cat}/{pkg}/{pkg}-1.0.0.ebuild'
    ebuild_path.parent.mkdir(parents=True)
    ebuild_path.write_text('SHA="1234567"\n', encoding='utf-8')
    mock_settings.auto_update_flag = True
    mock_settings.nodejs_packages = {cp}
    mock_settings.dist_force_upload_flag = force_upload
    mocker.patch('livecheck.main.get_old_sha', return_value='1234567')
    mocker.patch('livecheck.main.remove_leading_zeros', side_effect=lambda v: v)
    mocker.patch('livecheck.main.compare_versions', return_value=True)
    mocker.patch('livecheck.main.catpkg_catpkgsplit', return_value=(cp, cat, pkg, '1.0.0-r1'))
    versions = {'1.0.0': ('1.0.0', 'r0'), '1.0.0-r1': ('1.0.0', 'r1'), '1.1.0': ('1.1.0', 'r0')}
    mocker.patch('livecheck.main.catpkgsplit2',
                 side_effect=lambda atom: (cat, pkg, *versions[atom.removeprefix(f'{cp}-')]))
    mocker.patch('livecheck.main.str_version', side_effect=lambda v, _: v)
    mocker.patch('livecheck.main.digest_ebuild', return_value=True)
    mocker.patch('livecheck.main.get_fetch_map',
                 new_callable=mocker.AsyncMock,
                 return_value={source: ()})
    mocker.patch('livecheck.main.is_sha', return_value=True)
    mocker.patch('livecheck.main.process_submodules', side_effect=lambda *a, **_: a[1])
    mocker.patch('livecheck.main.execute_hooks')
    mock_anyio_path_instance = mocker.AsyncMock()
    mock_anyio_path_instance.read_text = mocker.AsyncMock(return_value='SHA="1234567"\n')
    mock_anyio_path_instance.write_text = mocker.AsyncMock()
    mock_anyio_path_instance.exists = mocker.AsyncMock(return_value=True)
    mock_anyio_path_instance.read_bytes = mocker.AsyncMock(return_value=manifest)
    mocker.patch('livecheck.main.AnyioPath', return_value=mock_anyio_path_instance)
    mocker.patch('livecheck.main.get_aux',
                 new_callable=mocker.AsyncMock,
                 return_value=['https://homepage'])
    mock_async_proc = mocker.AsyncMock()
    mock_async_proc.wait = mocker.AsyncMock(return_value=0)
    mocker.patch('livecheck.main.asyncio.create_subprocess_exec', return_value=mock_async_proc)
    mocker.patch('livecheck.main.check_nodejs_requirements', return_value=True)
    mock_remove_nodejs_url = mocker.patch('livecheck.main.remove_nodejs_url',
                                          side_effect=lambda content: content)
    mock_update_nodejs_ebuild = mocker.patch('livecheck.main.update_nodejs_ebuild')
    await do_main(cat=cat,
                  ebuild_version='1.0.0',
                  hash_date='',
                  hook_dir=None,
                  last_version=last_version,
                  pkg=pkg,
                  search_dir=tmp_path,
                  settings=mock_settings,
                  top_hash='abcdef1',
                  url='https://example.com')
    assert mock_remove_nodejs_url.called is regenerated
    assert mock_update_nodejs_ebuild.called is regenerated
    assert 'Invalid extension.' not in caplog.messages


@pytest.mark.asyncio
async def test_do_main_revision_retains_recorded_crates_archive(mocker: MockerFixture,
                                                                tmp_path: Path,
                                                                mock_settings: Mock) -> None:
    cat = 'cat'
    pkg = 'pkg'
    cp = f'{cat}/{pkg}'
    ebuild_path = tmp_path / f'{cat}/{pkg}/{pkg}-1.0.0.ebuild'
    ebuild_path.parent.mkdir(parents=True)
    ebuild_path.write_text('SHA="1234567"\n', encoding='utf-8')
    mock_settings.auto_update_flag = True
    mock_settings.crates_packages = {cp: True}
    mock_settings.crates_mode = {}
    mock_settings.dist_force_upload_flag = False
    mocker.patch('livecheck.main.get_old_sha', return_value='1234567')
    mocker.patch('livecheck.main.remove_leading_zeros', side_effect=lambda v: v)
    mocker.patch('livecheck.main.compare_versions', return_value=True)
    mocker.patch('livecheck.main.catpkg_catpkgsplit', return_value=(cp, cat, pkg, '1.0.0-r1'))
    versions = {'1.0.0': ('1.0.0', 'r0'), '1.0.0-r1': ('1.0.0', 'r1')}
    mocker.patch('livecheck.main.catpkgsplit2',
                 side_effect=lambda atom: (cat, pkg, *versions[atom.removeprefix(f'{cp}-')]))
    mocker.patch('livecheck.main.str_version', side_effect=lambda v, _: v)
    mocker.patch('livecheck.main.digest_ebuild', return_value=True)
    mocker.patch('livecheck.main.get_fetch_map',
                 new_callable=mocker.AsyncMock,
                 return_value={'pkg-1.0.0.tar.gz': ()})
    mocker.patch('livecheck.main.is_sha', return_value=True)
    mocker.patch('livecheck.main.process_submodules', side_effect=lambda *a, **_: a[1])
    mocker.patch('livecheck.main.execute_hooks')
    mock_anyio_path_instance = mocker.AsyncMock()
    mock_anyio_path_instance.read_text = mocker.AsyncMock(return_value='SHA="1234567"\n')
    mock_anyio_path_instance.write_text = mocker.AsyncMock()
    mock_anyio_path_instance.exists = mocker.AsyncMock(return_value=True)
    mock_anyio_path_instance.read_bytes = mocker.AsyncMock(
        return_value=b'DIST pkg-1.0.0-crates.tar.xz 10 BLAKE2B aa SHA512 bb\n')
    mocker.patch('livecheck.main.AnyioPath', return_value=mock_anyio_path_instance)
    mocker.patch('livecheck.main.get_aux',
                 new_callable=mocker.AsyncMock,
                 return_value=['https://homepage'])
    mock_async_proc = mocker.AsyncMock()
    mock_async_proc.wait = mocker.AsyncMock(return_value=0)
    mocker.patch('livecheck.main.asyncio.create_subprocess_exec', return_value=mock_async_proc)
    mock_remove_crates_url = mocker.patch('livecheck.main.remove_crates_url')
    mock_update_crates_ebuild = mocker.patch('livecheck.main.update_crates_ebuild')
    await do_main(cat=cat,
                  ebuild_version='1.0.0',
                  hash_date='',
                  hook_dir=None,
                  last_version='',
                  pkg=pkg,
                  search_dir=tmp_path,
                  settings=mock_settings,
                  top_hash='abcdef1',
                  url='https://example.com')
    mock_remove_crates_url.assert_not_called()
    mock_update_crates_ebuild.assert_not_called()


@pytest.mark.asyncio
async def test_do_main_nodejs_packages_custom_manager(mocker: MockerFixture, tmp_path: Path,
                                                      mock_settings: Mock) -> None:
    cat = 'cat'
    pkg = 'pkg'
    ebuild_version = '1.0.0'
    last_version = '1.0.1'
    top_hash = 'abcdef1'
    hash_date = ''
    url = 'https://example.com'
    hook_dir = None
    search_dir = tmp_path
    cp = f'{cat}/{pkg}'
    ebuild_path = tmp_path / f'{cat}/{pkg}/{pkg}-1.0.0.ebuild'
    ebuild_path.parent.mkdir(parents=True)
    ebuild_path.write_text('SHA="1234567"\n', encoding='utf-8')
    mock_settings.auto_update_flag = True
    mock_settings.nodejs_packages = {cp}
    mock_settings.nodejs_package_managers = {cp: 'yarn'}
    mock_settings.get_package_manager.side_effect = (
        lambda name: mock_settings.nodejs_package_managers.get(name, 'npm'))
    mocker.patch('livecheck.main.get_old_sha', return_value='1234567')
    mocker.patch('livecheck.main.replace_date_in_ebuild', side_effect=lambda v, _, __: v)
    mocker.patch('livecheck.main.remove_leading_zeros', side_effect=lambda v: v)
    mocker.patch('livecheck.main.compare_versions', return_value=True)
    mocker.patch('livecheck.main.catpkg_catpkgsplit', return_value=(cp, cat, pkg, last_version))
    mocker.patch('livecheck.main.catpkgsplit2', return_value=(cat, pkg, last_version, 'r0'))
    mocker.patch('livecheck.main.str_version', side_effect=lambda v, _: v)
    mocker.patch('livecheck.main.digest_ebuild', return_value=True)
    mocker.patch('livecheck.main.get_fetch_map', new_callable=mocker.AsyncMock, return_value={})
    mocker.patch('livecheck.main.is_sha', return_value=True)
    mocker.patch('livecheck.main.process_submodules', side_effect=lambda *a, **_: a[1])
    mocker.patch('livecheck.main.execute_hooks')
    mock_anyio_path_instance = mocker.AsyncMock()
    mock_anyio_path_instance.read_text = mocker.AsyncMock(return_value='SHA="1234567"\n')
    mock_anyio_path_instance.write_text = mocker.AsyncMock()
    mocker.patch('livecheck.main.AnyioPath', return_value=mock_anyio_path_instance)
    mock_write = mock_anyio_path_instance.write_text
    mocker.patch('livecheck.main.get_aux',
                 new_callable=mocker.AsyncMock,
                 return_value=['https://homepage'])
    mock_async_proc = mocker.AsyncMock()
    mock_async_proc.wait = mocker.AsyncMock(return_value=0)
    mocker.patch('livecheck.main.asyncio.create_subprocess_exec', return_value=mock_async_proc)
    mocker.patch('livecheck.main.check_nodejs_requirements', return_value=True)
    mock_update_nodejs_ebuild = mocker.patch('livecheck.main.update_nodejs_ebuild')

    await do_main(cat=cat,
                  ebuild_version=ebuild_version,
                  hash_date=hash_date,
                  hook_dir=hook_dir,
                  last_version=last_version,
                  pkg=pkg,
                  search_dir=search_dir,
                  settings=mock_settings,
                  top_hash=top_hash,
                  url=url)

    mock_update_nodejs_ebuild.assert_called_once_with(
        f'{search_dir}/{cat}/{pkg}/{pkg}-{last_version}.ebuild',
        mocker.ANY, {},
        'yarn',
        archive_mode=mocker.ANY,
        dist_settings=mocker.ANY,
        omit_dev=mocker.ANY,
        previous_digest=None,
        workspaces=mocker.ANY)
    mock_write.assert_called_once_with('abcdef1', encoding='utf-8')


@pytest.mark.asyncio
@pytest.mark.parametrize('digest', ['fedcba9876543210', None])
async def test_do_main_nodejs_lockfile_archive(mocker: MockerFixture, tmp_path: Path,
                                               mock_settings: Mock, digest: str | None) -> None:
    cat = 'cat'
    pkg = 'pkg'
    last_version = '1.0.1'
    cp = f'{cat}/{pkg}'
    content = ('SRC_URI="https://example.com/${P}.tar.gz\n'
               '\thttps://example.com/dist/${PN}-0123456789abcdef-node_modules.tar.xz"\n')
    ebuild_path = tmp_path / f'{cat}/{pkg}/{pkg}-1.0.0.ebuild'
    ebuild_path.parent.mkdir(parents=True)
    ebuild_path.write_text(content, encoding='utf-8')
    mock_settings.auto_update_flag = True
    mock_settings.nodejs_packages = {cp}
    mock_settings.nodejs_workspaces = {cp: ('mobile',)}
    mock_settings.get_archive_mode.return_value = 'lockfile'
    mocker.patch('livecheck.main.get_old_sha', return_value='')
    mocker.patch('livecheck.main.replace_date_in_ebuild', side_effect=lambda v, _, __: v)
    mocker.patch('livecheck.main.remove_leading_zeros', side_effect=lambda v: v)
    mocker.patch('livecheck.main.compare_versions', return_value=True)
    mocker.patch('livecheck.main.catpkg_catpkgsplit', return_value=(cp, cat, pkg, last_version))
    mocker.patch('livecheck.main.catpkgsplit2', return_value=(cat, pkg, last_version, 'r0'))
    mocker.patch('livecheck.main.str_version', side_effect=lambda v, _: v)
    mocker.patch('livecheck.main.digest_ebuild', return_value=True)
    mocker.patch('livecheck.main.get_fetch_map', new_callable=mocker.AsyncMock, return_value={})
    mocker.patch('livecheck.main.is_sha', return_value=False)
    mocker.patch('livecheck.main.execute_hooks')
    mock_anyio_path_instance = mocker.AsyncMock()
    mock_anyio_path_instance.read_text = mocker.AsyncMock(return_value=content)
    mock_anyio_path_instance.write_text = mocker.AsyncMock()
    mocker.patch('livecheck.main.AnyioPath', return_value=mock_anyio_path_instance)
    mocker.patch('livecheck.main.get_aux',
                 new_callable=mocker.AsyncMock,
                 return_value=['https://homepage'])
    mocker.patch('livecheck.main.check_nodejs_requirements', return_value=True)
    mock_update_nodejs_ebuild = mocker.patch('livecheck.main.update_nodejs_ebuild',
                                             return_value=digest)
    if digest is None:
        with pytest.raises(UpdateError):
            await do_main(cat=cat,
                          ebuild_version='1.0.0',
                          hash_date='',
                          hook_dir=None,
                          last_version=last_version,
                          pkg=pkg,
                          search_dir=tmp_path,
                          settings=mock_settings,
                          top_hash='',
                          url='https://example.com')
        return
    await do_main(cat=cat,
                  ebuild_version='1.0.0',
                  hash_date='',
                  hook_dir=None,
                  last_version=last_version,
                  pkg=pkg,
                  search_dir=tmp_path,
                  settings=mock_settings,
                  top_hash='',
                  url='https://example.com')

    assert mock_update_nodejs_ebuild.call_args.kwargs['previous_digest'] == '0123456789abcdef'
    assert mock_update_nodejs_ebuild.call_args.kwargs['workspaces'] == ('mobile',)
    mock_anyio_path_instance.write_text.assert_called_with(content.replace(
        '0123456789abcdef', digest),
                                                           encoding='utf-8')


@pytest.mark.asyncio
@pytest.mark.parametrize('maven_digest', ['bbbbbbbbbbbbbbbb', None])
async def test_do_main_lockfile_archives(mocker: MockerFixture, tmp_path: Path, mock_settings: Mock,
                                         maven_digest: str | None) -> None:
    cat = 'cat'
    pkg = 'pkg'
    last_version = '1.0.1'
    cp = f'{cat}/{pkg}'
    content = ('SRC_URI="https://example.com/${P}.tar.gz\n'
               '\thttps://example.com/dist/${P}-vendor.tar.xz\n'
               '\thttps://example.com/dist/${PN}-0123456789abcdef-mvn.tar.xz"\n')
    ebuild_path = tmp_path / f'{cat}/{pkg}/{pkg}-1.0.0.ebuild'
    ebuild_path.parent.mkdir(parents=True)
    ebuild_path.write_text(content, encoding='utf-8')
    mock_settings.auto_update_flag = True
    mock_settings.gomodule_packages = {cp}
    mock_settings.maven_packages = {cp}
    mock_settings.get_archive_mode.return_value = 'lockfile'
    mocker.patch('livecheck.main.get_old_sha', return_value='')
    mocker.patch('livecheck.main.replace_date_in_ebuild', side_effect=lambda v, _, __: v)
    mocker.patch('livecheck.main.remove_leading_zeros', side_effect=lambda v: v)
    mocker.patch('livecheck.main.compare_versions', return_value=True)
    mocker.patch('livecheck.main.catpkg_catpkgsplit', return_value=(cp, cat, pkg, last_version))
    mocker.patch('livecheck.main.catpkgsplit2', return_value=(cat, pkg, last_version, 'r0'))
    mocker.patch('livecheck.main.str_version', side_effect=lambda v, _: v)
    mocker.patch('livecheck.main.digest_ebuild', return_value=True)
    mocker.patch('livecheck.main.get_fetch_map', new_callable=mocker.AsyncMock, return_value={})
    mocker.patch('livecheck.main.is_sha', return_value=False)
    mocker.patch('livecheck.main.execute_hooks')
    mock_anyio_path_instance = mocker.AsyncMock()
    mock_anyio_path_instance.read_text = mocker.AsyncMock(return_value=content)
    mock_anyio_path_instance.write_text = mocker.AsyncMock()
    mocker.patch('livecheck.main.AnyioPath', return_value=mock_anyio_path_instance)
    mocker.patch('livecheck.main.get_aux',
                 new_callable=mocker.AsyncMock,
                 return_value=['https://homepage'])
    mocker.patch('livecheck.main.check_gomodule_requirements', return_value=True)
    mocker.patch('livecheck.main.check_maven_requirements', return_value=True)
    update_gomodule = mocker.patch('livecheck.main.update_gomodule_ebuild',
                                   return_value='aaaaaaaaaaaaaaaa')
    update_maven = mocker.patch('livecheck.main.update_maven_ebuild', return_value=maven_digest)
    log = mocker.patch('livecheck.main.log')
    kwargs: dict[str, Any] = {
        'cat': cat,
        'ebuild_version': '1.0.0',
        'hash_date': '',
        'hook_dir': None,
        'last_version': last_version,
        'pkg': pkg,
        'search_dir': tmp_path,
        'settings': mock_settings,
        'top_hash': '',
        'url': 'https://example.com'
    }
    if maven_digest is None:
        with pytest.raises(UpdateError):
            await do_main(**kwargs)
        log.error.assert_called_with('Error updating the `%s` archive of `%s`.', '-mvn.tar.xz',
                                     mocker.ANY)
        mock_anyio_path_instance.write_text.assert_called_with(content, encoding='utf-8')
        return
    await do_main(**kwargs)

    assert update_gomodule.call_args.kwargs['archive_mode'] == 'lockfile'
    assert update_gomodule.call_args.kwargs['previous_digest'] is None
    assert update_maven.call_args.kwargs['previous_digest'] == '0123456789abcdef'
    mock_anyio_path_instance.write_text.assert_called_with(
        'SRC_URI="https://example.com/${P}.tar.gz\n'
        '\thttps://example.com/dist/${PN}-aaaaaaaaaaaaaaaa-vendor.tar.xz\n'
        '\thttps://example.com/dist/${PN}-bbbbbbbbbbbbbbbb-mvn.tar.xz"\n',
        encoding='utf-8')


@pytest.mark.asyncio
async def test_do_main_composer_packages(mocker: MockerFixture, tmp_path: Path,
                                         mock_settings: Mock) -> None:
    cat = 'cat'
    pkg = 'pkg'
    ebuild_version = '1.0.0'
    last_version = '1.0.1'
    top_hash = 'abcdef1'
    hash_date = ''
    url = 'https://example.com'
    hook_dir = None
    search_dir = tmp_path
    cp = f'{cat}/{pkg}'
    ebuild_path = tmp_path / f'{cat}/{pkg}/{pkg}-1.0.0.ebuild'
    ebuild_path.parent.mkdir(parents=True)
    ebuild_path.write_text('SHA="1234567"\n', encoding='utf-8')
    mock_settings.auto_update_flag = True
    mock_settings.composer_packages = {cp}
    mocker.patch('livecheck.main.get_old_sha', return_value='1234567')
    mocker.patch('livecheck.main.replace_date_in_ebuild', side_effect=lambda v, _, __: v)
    mocker.patch('livecheck.main.remove_leading_zeros', side_effect=lambda v: v)
    mocker.patch('livecheck.main.compare_versions', return_value=True)
    mocker.patch('livecheck.main.catpkg_catpkgsplit', return_value=(cp, cat, pkg, last_version))
    mocker.patch('livecheck.main.catpkgsplit2', return_value=(cat, pkg, last_version, 'r0'))
    mocker.patch('livecheck.main.str_version', side_effect=lambda v, _: v)
    mocker.patch('livecheck.main.digest_ebuild', return_value=True)
    mocker.patch('livecheck.main.get_fetch_map', new_callable=mocker.AsyncMock, return_value={})
    mocker.patch('livecheck.main.is_sha', return_value=True)
    mocker.patch('livecheck.main.process_submodules', side_effect=lambda *a, **_: a[1])
    mocker.patch('livecheck.main.execute_hooks')
    mock_anyio_path_instance = mocker.AsyncMock()
    mock_anyio_path_instance.read_text = mocker.AsyncMock(return_value='SHA="1234567"\n')
    mock_anyio_path_instance.write_text = mocker.AsyncMock()
    mocker.patch('livecheck.main.AnyioPath', return_value=mock_anyio_path_instance)
    mock_write = mock_anyio_path_instance.write_text
    mocker.patch('livecheck.main.get_aux',
                 new_callable=mocker.AsyncMock,
                 return_value=['https://homepage'])
    mock_async_proc = mocker.AsyncMock()
    mock_async_proc.wait = mocker.AsyncMock(return_value=0)
    mocker.patch('livecheck.main.asyncio.create_subprocess_exec', return_value=mock_async_proc)
    mocker.patch('livecheck.main.check_composer_requirements', return_value=True)
    mock_update_composer_ebuild = mocker.patch('livecheck.main.update_composer_ebuild')
    await do_main(cat=cat,
                  ebuild_version=ebuild_version,
                  hash_date=hash_date,
                  hook_dir=hook_dir,
                  last_version=last_version,
                  pkg=pkg,
                  search_dir=search_dir,
                  settings=mock_settings,
                  top_hash=top_hash,
                  url=url)
    mock_update_composer_ebuild.assert_called_once_with(
        f'{search_dir}/{cat}/{pkg}/{pkg}-{last_version}.ebuild',
        mocker.ANY, {},
        archive_mode='version',
        dist_settings=mocker.ANY,
        previous_digest=None)
    mock_write.assert_called_once_with('abcdef1', encoding='utf-8')


@pytest.mark.asyncio
async def test_do_main_maven_packages(mocker: MockerFixture, tmp_path: Path,
                                      mock_settings: Mock) -> None:
    cat = 'cat'
    pkg = 'pkg'
    ebuild_version = '1.0.0'
    last_version = '1.0.1'
    top_hash = 'abcdef1'
    hash_date = ''
    url = 'https://example.com'
    hook_dir = None
    search_dir = tmp_path
    cp = f'{cat}/{pkg}'
    ebuild_path = tmp_path / f'{cat}/{pkg}/{pkg}-1.0.0.ebuild'
    ebuild_path.parent.mkdir(parents=True)
    ebuild_path.write_text('SHA="1234567"\n', encoding='utf-8')
    mock_settings.auto_update_flag = True
    mock_settings.maven_packages = {cp}
    mocker.patch('livecheck.main.get_old_sha', return_value='1234567')
    mocker.patch('livecheck.main.replace_date_in_ebuild', side_effect=lambda v, _, __: v)
    mocker.patch('livecheck.main.remove_leading_zeros', side_effect=lambda v: v)
    mocker.patch('livecheck.main.compare_versions', return_value=True)
    mocker.patch('livecheck.main.catpkg_catpkgsplit', return_value=(cp, cat, pkg, last_version))
    mocker.patch('livecheck.main.catpkgsplit2', return_value=(cat, pkg, last_version, 'r0'))
    mocker.patch('livecheck.main.str_version', side_effect=lambda v, _: v)
    mocker.patch('livecheck.main.digest_ebuild', return_value=True)
    mocker.patch('livecheck.main.get_fetch_map', new_callable=mocker.AsyncMock, return_value={})
    mocker.patch('livecheck.main.is_sha', return_value=True)
    mocker.patch('livecheck.main.process_submodules', side_effect=lambda *a, **_: a[1])
    mocker.patch('livecheck.main.execute_hooks')
    mock_anyio_path_instance = mocker.AsyncMock()
    mock_anyio_path_instance.read_text = mocker.AsyncMock(return_value='SHA="1234567"\n')
    mock_anyio_path_instance.write_text = mocker.AsyncMock()
    mocker.patch('livecheck.main.AnyioPath', return_value=mock_anyio_path_instance)
    mock_write = mock_anyio_path_instance.write_text
    mocker.patch('livecheck.main.get_aux',
                 new_callable=mocker.AsyncMock,
                 return_value=['https://homepage'])
    mock_async_proc = mocker.AsyncMock()
    mock_async_proc.wait = mocker.AsyncMock(return_value=0)
    mocker.patch('livecheck.main.asyncio.create_subprocess_exec', return_value=mock_async_proc)
    mocker.patch('livecheck.main.check_maven_requirements', return_value=True)
    mock_update_maven_ebuild = mocker.patch('livecheck.main.update_maven_ebuild')
    await do_main(cat=cat,
                  ebuild_version=ebuild_version,
                  hash_date=hash_date,
                  hook_dir=hook_dir,
                  last_version=last_version,
                  pkg=pkg,
                  search_dir=search_dir,
                  settings=mock_settings,
                  top_hash=top_hash,
                  url=url)
    mock_update_maven_ebuild.assert_called_once_with(
        f'{search_dir}/{cat}/{pkg}/{pkg}-{last_version}.ebuild',
        mocker.ANY, {},
        archive_mode='version',
        dist_settings=mocker.ANY,
        previous_digest=None)
    mock_write.assert_called_once_with('abcdef1', encoding='utf-8')


@pytest.mark.asyncio
async def test_do_main_yarn_base_packages(mocker: MockerFixture, tmp_path: Path,
                                          mock_settings: Mock) -> None:
    cat = 'cat'
    pkg = 'pkg'
    ebuild_version = '1.0.0'
    last_version = '1.0.1'
    top_hash = 'abcdef1'
    hash_date = ''
    url = 'https://example.com'
    hook_dir = None
    search_dir = tmp_path
    cp = f'{cat}/{pkg}'
    ebuild_path = tmp_path / f'{cat}/{pkg}/{pkg}-1.0.0.ebuild'
    ebuild_path.parent.mkdir(parents=True)
    ebuild_path.write_text('SHA="1234567"\n', encoding='utf-8')
    mock_settings.auto_update_flag = True
    mock_settings.yarn_base_packages = {cp: ''}
    mocker.patch('livecheck.main.get_old_sha', return_value='1234567')
    mocker.patch('livecheck.main.replace_date_in_ebuild', side_effect=lambda v, _, __: v)
    mocker.patch('livecheck.main.remove_leading_zeros', side_effect=lambda v: v)
    mocker.patch('livecheck.main.compare_versions', return_value=True)
    mocker.patch('livecheck.main.catpkg_catpkgsplit', return_value=(cp, cat, pkg, last_version))
    mocker.patch('livecheck.main.catpkgsplit2', return_value=(cat, pkg, last_version, 'r0'))
    mocker.patch('livecheck.main.str_version', side_effect=lambda v, _: v)
    mocker.patch('livecheck.main.digest_ebuild', return_value=True)
    mocker.patch('livecheck.main.get_fetch_map', new_callable=mocker.AsyncMock, return_value={})
    mocker.patch('livecheck.main.is_sha', return_value=True)
    mocker.patch('livecheck.main.process_submodules', side_effect=lambda *a, **_: a[1])
    mocker.patch('livecheck.main.execute_hooks')
    mock_anyio_path_instance = mocker.AsyncMock()
    mock_anyio_path_instance.read_text = mocker.AsyncMock(return_value='SHA="1234567"\n')
    mock_anyio_path_instance.write_text = mocker.AsyncMock()
    mocker.patch('livecheck.main.AnyioPath', return_value=mock_anyio_path_instance)
    mock_write = mock_anyio_path_instance.write_text
    mocker.patch('livecheck.main.get_aux',
                 new_callable=mocker.AsyncMock,
                 return_value=['https://homepage'])
    mock_async_proc = mocker.AsyncMock()
    mock_async_proc.wait = mocker.AsyncMock(return_value=0)
    mocker.patch('livecheck.main.asyncio.create_subprocess_exec', return_value=mock_async_proc)
    mocker.patch('livecheck.main.check_yarn_requirements', return_value=True)
    mock_update_yarn_ebuild = mocker.patch('livecheck.main.update_yarn_ebuild')
    await do_main(cat=cat,
                  ebuild_version=ebuild_version,
                  hash_date=hash_date,
                  hook_dir=hook_dir,
                  last_version=last_version,
                  pkg=pkg,
                  search_dir=search_dir,
                  settings=mock_settings,
                  top_hash=top_hash,
                  url=url)
    mock_update_yarn_ebuild.assert_called_once_with(
        f'{search_dir}/{cat}/{pkg}/{pkg}-{last_version}.ebuild', '', 'pkg', mocker.ANY)
    mock_write.assert_called_once_with('abcdef1', encoding='utf-8')


@pytest.mark.asyncio
async def test_do_main_go_sum_uri(mocker: MockerFixture, tmp_path: Path,
                                  mock_settings: Mock) -> None:
    cat = 'cat'
    pkg = 'pkg'
    ebuild_version = '1.0.0'
    last_version = '1.0.1'
    top_hash = 'abcdef1'
    hash_date = ''
    url = 'https://example.com'
    hook_dir = None
    search_dir = tmp_path
    cp = f'{cat}/{pkg}'
    ebuild_path = tmp_path / f'{cat}/{pkg}/{pkg}-1.0.0.ebuild'
    ebuild_path.parent.mkdir(parents=True)
    ebuild_path.write_text('SHA="1234567"\n', encoding='utf-8')
    mock_settings.auto_update_flag = True
    mock_settings.go_sum_uri = {cp: ''}
    mocker.patch('livecheck.main.get_old_sha', return_value='1234567')
    mocker.patch('livecheck.main.replace_date_in_ebuild', side_effect=lambda v, _, __: v)
    mocker.patch('livecheck.main.remove_leading_zeros', side_effect=lambda v: v)
    mocker.patch('livecheck.main.compare_versions', return_value=True)
    mocker.patch('livecheck.main.catpkg_catpkgsplit', return_value=(cp, cat, pkg, last_version))
    mocker.patch('livecheck.main.catpkgsplit2', return_value=(cat, pkg, last_version, 'r0'))
    mocker.patch('livecheck.main.str_version', side_effect=lambda v, _: v)
    mocker.patch('livecheck.main.digest_ebuild', return_value=True)
    mocker.patch('livecheck.main.get_fetch_map', new_callable=mocker.AsyncMock, return_value={})
    mocker.patch('livecheck.main.is_sha', return_value=True)
    mocker.patch('livecheck.main.process_submodules', side_effect=lambda *a, **_: a[1])
    mocker.patch('livecheck.main.execute_hooks')
    mock_anyio_path_instance = mocker.AsyncMock()
    mock_anyio_path_instance.read_text = mocker.AsyncMock(return_value='SHA="1234567"\n')
    mock_anyio_path_instance.write_text = mocker.AsyncMock()
    mocker.patch('livecheck.main.AnyioPath', return_value=mock_anyio_path_instance)
    mock_write = mock_anyio_path_instance.write_text
    mocker.patch('livecheck.main.get_aux',
                 new_callable=mocker.AsyncMock,
                 return_value=['https://homepage'])
    mock_async_proc = mocker.AsyncMock()
    mock_async_proc.wait = mocker.AsyncMock(return_value=0)
    mocker.patch('livecheck.main.asyncio.create_subprocess_exec', return_value=mock_async_proc)
    mock_update_go_ebuild = mocker.patch('livecheck.main.update_go_ebuild')
    await do_main(cat=cat,
                  ebuild_version=ebuild_version,
                  hash_date=hash_date,
                  hook_dir=hook_dir,
                  last_version=last_version,
                  pkg=pkg,
                  search_dir=search_dir,
                  settings=mock_settings,
                  top_hash=top_hash,
                  url=url)
    mock_update_go_ebuild.assert_called_once_with(
        f'{search_dir}/{cat}/{pkg}/{pkg}-{last_version}.ebuild', 'abcdef1', '')
    mock_write.assert_called_once_with('abcdef1', encoding='utf-8')


@pytest.mark.asyncio
async def test_do_main_dotnet_projects(mocker: MockerFixture, tmp_path: Path,
                                       mock_settings: Mock) -> None:
    cat = 'cat'
    pkg = 'pkg'
    ebuild_version = '1.0.0'
    last_version = '1.0.1'
    top_hash = 'abcdef1'
    hash_date = ''
    url = 'https://example.com'
    hook_dir = None
    search_dir = tmp_path
    cp = f'{cat}/{pkg}'
    ebuild_path = tmp_path / f'{cat}/{pkg}/{pkg}-1.0.0.ebuild'
    ebuild_path.parent.mkdir(parents=True)
    ebuild_path.write_text('SHA="1234567"\n', encoding='utf-8')
    mock_settings.auto_update_flag = True
    mock_settings.dotnet_projects = {cp: ''}
    mocker.patch('livecheck.main.check_dotnet_requirements', return_value=True)
    mocker.patch('livecheck.main.get_old_sha', return_value='1234567')
    mocker.patch('livecheck.main.replace_date_in_ebuild', side_effect=lambda v, _, __: v)
    mocker.patch('livecheck.main.remove_leading_zeros', side_effect=lambda v: v)
    mocker.patch('livecheck.main.compare_versions', return_value=True)
    mocker.patch('livecheck.main.catpkg_catpkgsplit', return_value=(cp, cat, pkg, last_version))
    mocker.patch('livecheck.main.catpkgsplit2', return_value=(cat, pkg, last_version, 'r0'))
    mocker.patch('livecheck.main.str_version', side_effect=lambda v, _: v)
    mocker.patch('livecheck.main.digest_ebuild', return_value=True)
    mocker.patch('livecheck.main.get_fetch_map', new_callable=mocker.AsyncMock, return_value={})
    mocker.patch('livecheck.main.is_sha', return_value=True)
    mocker.patch('livecheck.main.process_submodules', side_effect=lambda *a, **_: a[1])
    mocker.patch('livecheck.main.execute_hooks')
    mock_anyio_path_instance = mocker.AsyncMock()
    mock_anyio_path_instance.read_text = mocker.AsyncMock(return_value='SHA="1234567"\n')
    mock_anyio_path_instance.write_text = mocker.AsyncMock()
    mocker.patch('livecheck.main.AnyioPath', return_value=mock_anyio_path_instance)
    mock_write = mock_anyio_path_instance.write_text
    mocker.patch('livecheck.main.get_aux',
                 new_callable=mocker.AsyncMock,
                 return_value=['https://homepage'])
    mock_async_proc = mocker.AsyncMock()
    mock_async_proc.wait = mocker.AsyncMock(return_value=0)
    mocker.patch('livecheck.main.asyncio.create_subprocess_exec', return_value=mock_async_proc)
    mock_update_dotnet_ebuild = mocker.patch('livecheck.main.update_dotnet_ebuild')
    await do_main(cat=cat,
                  ebuild_version=ebuild_version,
                  hash_date=hash_date,
                  hook_dir=hook_dir,
                  last_version=last_version,
                  pkg=pkg,
                  search_dir=search_dir,
                  settings=mock_settings,
                  top_hash=top_hash,
                  url=url)
    mock_update_dotnet_ebuild.assert_called_once_with(
        f'{search_dir}/{cat}/{pkg}/{pkg}-{last_version}.ebuild', '')
    mock_write.assert_called_once_with('abcdef1', encoding='utf-8')


@pytest.mark.asyncio
async def test_do_main_dotnet_archive_packages(mocker: MockerFixture, tmp_path: Path,
                                               mock_settings: Mock) -> None:
    cat = 'cat'
    pkg = 'pkg'
    ebuild_version = '1.0.0'
    last_version = '1.0.1'
    top_hash = 'abcdef1'
    hash_date = ''
    url = 'https://example.com'
    hook_dir = None
    search_dir = tmp_path
    cp = f'{cat}/{pkg}'
    ebuild_path = tmp_path / f'{cat}/{pkg}/{pkg}-1.0.0.ebuild'
    ebuild_path.parent.mkdir(parents=True)
    ebuild_path.write_text('SHA="1234567"\n', encoding='utf-8')
    mock_settings.auto_update_flag = True
    mock_settings.dotnet_projects = {cp: 'proj.csproj'}
    mock_settings.dotnet_packages = {cp: True}
    mocker.patch('livecheck.main.check_dotnet_requirements', return_value=True)
    mocker.patch('livecheck.main.get_old_sha', return_value='1234567')
    mocker.patch('livecheck.main.replace_date_in_ebuild', side_effect=lambda v, _, __: v)
    mocker.patch('livecheck.main.remove_leading_zeros', side_effect=lambda v: v)
    mocker.patch('livecheck.main.compare_versions', return_value=True)
    mocker.patch('livecheck.main.catpkg_catpkgsplit', return_value=(cp, cat, pkg, last_version))
    mocker.patch('livecheck.main.catpkgsplit2', return_value=(cat, pkg, last_version, 'r0'))
    mocker.patch('livecheck.main.str_version', side_effect=lambda v, _: v)
    mocker.patch('livecheck.main.digest_ebuild', return_value=True)
    mocker.patch('livecheck.main.get_fetch_map', new_callable=mocker.AsyncMock, return_value={})
    mocker.patch('livecheck.main.is_sha', return_value=True)
    mocker.patch('livecheck.main.process_submodules', side_effect=lambda *a, **_: a[1])
    mocker.patch('livecheck.main.execute_hooks')
    mock_anyio_path_instance = mocker.AsyncMock()
    mock_anyio_path_instance.read_text = mocker.AsyncMock(return_value='SHA="1234567"\n')
    mock_anyio_path_instance.write_text = mocker.AsyncMock()
    mocker.patch('livecheck.main.AnyioPath', return_value=mock_anyio_path_instance)
    mocker.patch('livecheck.main.get_aux',
                 new_callable=mocker.AsyncMock,
                 return_value=['https://homepage'])
    mock_async_proc = mocker.AsyncMock()
    mock_async_proc.wait = mocker.AsyncMock(return_value=0)
    mocker.patch('livecheck.main.asyncio.create_subprocess_exec', return_value=mock_async_proc)
    mocker.patch('livecheck.main.update_dotnet_ebuild')
    mocker.patch('livecheck.main.remove_dotnet_url', side_effect=lambda c: c)
    mock_archive = mocker.patch('livecheck.main.update_dotnet_archive_ebuild')
    await do_main(cat=cat,
                  ebuild_version=ebuild_version,
                  hash_date=hash_date,
                  hook_dir=hook_dir,
                  last_version=last_version,
                  pkg=pkg,
                  search_dir=search_dir,
                  settings=mock_settings,
                  top_hash=top_hash,
                  url=url)
    mock_archive.assert_called_once()


@pytest.mark.asyncio
async def test_do_main_dotnet_recovers_on_exception(mocker: MockerFixture, tmp_path: Path,
                                                    mock_settings: Mock) -> None:
    cat = 'cat'
    pkg = 'pkg'
    ebuild_version = '1.0.0'
    last_version = '1.0.1'
    top_hash = 'abcdef1'
    hash_date = ''
    url = 'https://example.com'
    hook_dir = None
    search_dir = tmp_path
    cp = f'{cat}/{pkg}'
    ebuild_path = tmp_path / f'{cat}/{pkg}/{pkg}-1.0.0.ebuild'
    ebuild_path.parent.mkdir(parents=True)
    ebuild_path.write_text('SHA="1234567"\n', encoding='utf-8')
    mock_settings.auto_update_flag = True
    mock_settings.dotnet_projects = {cp: 'proj.csproj'}
    mocker.patch('livecheck.main.check_dotnet_requirements', return_value=True)
    mocker.patch('livecheck.main.get_old_sha', return_value='1234567')
    mocker.patch('livecheck.main.replace_date_in_ebuild', side_effect=lambda v, _, __: v)
    mocker.patch('livecheck.main.remove_leading_zeros', side_effect=lambda v: v)
    mocker.patch('livecheck.main.compare_versions', return_value=True)
    mocker.patch('livecheck.main.catpkg_catpkgsplit', return_value=(cp, cat, pkg, last_version))
    mocker.patch('livecheck.main.catpkgsplit2', return_value=(cat, pkg, last_version, 'r0'))
    mocker.patch('livecheck.main.str_version', side_effect=lambda v, _: v)
    mocker.patch('livecheck.main.digest_ebuild', return_value=True)
    mocker.patch('livecheck.main.get_fetch_map', new_callable=mocker.AsyncMock, return_value={})
    mocker.patch('livecheck.main.is_sha', return_value=True)
    mocker.patch('livecheck.main.process_submodules', side_effect=lambda *a, **_: a[1])
    mocker.patch('livecheck.main.execute_hooks')
    mock_anyio_path_instance = mocker.AsyncMock()
    mock_anyio_path_instance.read_text = mocker.AsyncMock(return_value='SHA="1234567"\n')
    mock_anyio_path_instance.write_text = mocker.AsyncMock()
    mocker.patch('livecheck.main.AnyioPath', return_value=mock_anyio_path_instance)
    mocker.patch('livecheck.main.get_aux',
                 new_callable=mocker.AsyncMock,
                 return_value=['https://homepage'])
    mock_async_proc = mocker.AsyncMock()
    mock_async_proc.wait = mocker.AsyncMock(return_value=0)
    mocker.patch('livecheck.main.asyncio.create_subprocess_exec', return_value=mock_async_proc)
    mocker.patch('livecheck.main.update_dotnet_ebuild', side_effect=RuntimeError('boom'))
    mock_jetbrains = mocker.patch('livecheck.main.update_jetbrains_ebuild')
    mock_settings.jetbrains_packages = {cp: True}
    with pytest.raises(UpdateError):
        await do_main(cat=cat,
                      ebuild_version=ebuild_version,
                      hash_date=hash_date,
                      hook_dir=hook_dir,
                      last_version=last_version,
                      pkg=pkg,
                      search_dir=search_dir,
                      settings=mock_settings,
                      top_hash=top_hash,
                      url=url)
    mock_jetbrains.assert_not_called()


@pytest.mark.asyncio
async def test_do_main_jetbrains_packages(mocker: MockerFixture, tmp_path: Path,
                                          mock_settings: Mock) -> None:
    cat = 'cat'
    pkg = 'pkg'
    ebuild_version = '1.0.0'
    last_version = '1.0.1'
    top_hash = 'abcdef1'
    hash_date = ''
    url = 'https://example.com'
    hook_dir = None
    search_dir = tmp_path
    cp = f'{cat}/{pkg}'
    ebuild_path = tmp_path / f'{cat}/{pkg}/{pkg}-1.0.0.ebuild'
    ebuild_path.parent.mkdir(parents=True)
    ebuild_path.write_text('SHA="1234567"\n', encoding='utf-8')
    mock_settings.auto_update_flag = True
    mock_settings.jetbrains_packages = {cp}
    mocker.patch('livecheck.main.get_old_sha', return_value='1234567')
    mocker.patch('livecheck.main.replace_date_in_ebuild', side_effect=lambda v, _, __: v)
    mocker.patch('livecheck.main.remove_leading_zeros', side_effect=lambda v: v)
    mocker.patch('livecheck.main.compare_versions', return_value=True)
    mocker.patch('livecheck.main.catpkg_catpkgsplit', return_value=(cp, cat, pkg, last_version))
    mocker.patch('livecheck.main.catpkgsplit2', return_value=(cat, pkg, last_version, 'r0'))
    mocker.patch('livecheck.main.str_version', side_effect=lambda v, _: v)
    mocker.patch('livecheck.main.digest_ebuild', return_value=True)
    mocker.patch('livecheck.main.get_fetch_map', new_callable=mocker.AsyncMock, return_value={})
    mocker.patch('livecheck.main.is_sha', return_value=True)
    mocker.patch('livecheck.main.process_submodules', side_effect=lambda *a, **_: a[1])
    mocker.patch('livecheck.main.execute_hooks')
    mock_anyio_path_instance = mocker.AsyncMock()
    mock_anyio_path_instance.read_text = mocker.AsyncMock(return_value='SHA="1234567"\n')
    mock_anyio_path_instance.write_text = mocker.AsyncMock()
    mocker.patch('livecheck.main.AnyioPath', return_value=mock_anyio_path_instance)
    mock_write = mock_anyio_path_instance.write_text
    mocker.patch('livecheck.main.get_aux',
                 new_callable=mocker.AsyncMock,
                 return_value=['https://homepage'])
    mock_async_proc = mocker.AsyncMock()
    mock_async_proc.wait = mocker.AsyncMock(return_value=0)
    mocker.patch('livecheck.main.asyncio.create_subprocess_exec', return_value=mock_async_proc)
    mock_update_jetbrains_ebuild = mocker.patch('livecheck.main.update_jetbrains_ebuild')
    await do_main(cat=cat,
                  ebuild_version=ebuild_version,
                  hash_date=hash_date,
                  hook_dir=hook_dir,
                  last_version=last_version,
                  pkg=pkg,
                  search_dir=search_dir,
                  settings=mock_settings,
                  top_hash=top_hash,
                  url=url)
    mock_update_jetbrains_ebuild.assert_called_once_with(
        f'{search_dir}/{cat}/{pkg}/{pkg}-{last_version}.ebuild')
    mock_write.assert_called_once_with('abcdef1', encoding='utf-8')


@pytest.mark.asyncio
async def test_do_main_type_checksum_updates_checksum_metadata(mocker: MockerFixture,
                                                               tmp_path: Path,
                                                               mock_settings: Mock) -> None:
    cat = 'cat'
    pkg = 'pkg'
    ebuild_version = '1.0.0'
    last_version = '1.0.1'
    top_hash = 'abcdef1'
    hash_date = '20240101'
    url = 'https://example.com'
    hook_dir = None
    search_dir = tmp_path
    cp = f'{cat}/{pkg}'
    ebuild_path = tmp_path / f'{cat}/{pkg}/{pkg}-1.0.0.ebuild'
    ebuild_path.parent.mkdir(parents=True)
    ebuild_path.write_text('SHA="1234567"\n', encoding='utf-8')
    mock_settings.auto_update_flag = True
    mock_settings.type_packages = {cp: 'checksum'}
    mock_settings.request_headers = {cp: {'Referer': 'https://example.com'}}
    mock_settings.request_params = {cp: {'key': 'value'}}
    mocker.patch('livecheck.main.get_old_sha', return_value='1234567')
    mocker.patch('livecheck.main.replace_date_in_ebuild', side_effect=lambda v, _, __: v)
    mocker.patch('livecheck.main.remove_leading_zeros', side_effect=lambda v: v)
    mocker.patch('livecheck.main.compare_versions', return_value=True)
    mocker.patch('livecheck.main.catpkg_catpkgsplit', return_value=(cp, cat, pkg, last_version))
    mocker.patch('livecheck.main.catpkgsplit2', return_value=(cat, pkg, last_version, 'r0'))
    mocker.patch('livecheck.main.str_version', side_effect=lambda v, _: v)
    mocker.patch('livecheck.main.digest_ebuild', return_value=True)
    mocker.patch('livecheck.main.get_fetch_map', new_callable=mocker.AsyncMock, return_value={})
    mocker.patch('livecheck.main.is_sha', return_value=True)
    mocker.patch('livecheck.main.process_submodules', side_effect=lambda *a, **_: a[1])
    mocker.patch('livecheck.main.execute_hooks')
    mock_anyio_path_instance = mocker.AsyncMock()
    mock_anyio_path_instance.read_text = mocker.AsyncMock(return_value='SHA="1234567"\n')
    mock_anyio_path_instance.write_text = mocker.AsyncMock()
    mocker.patch('livecheck.main.AnyioPath', return_value=mock_anyio_path_instance)
    mocker.patch('livecheck.main.remove_gomodule_url', return_value='Not the same content')
    mock_write = mock_anyio_path_instance.write_text
    mocker.patch('livecheck.main.get_aux',
                 new_callable=mocker.AsyncMock,
                 return_value=['https://homepage'])
    mock_async_proc = mocker.AsyncMock()
    mock_async_proc.wait = mocker.AsyncMock(return_value=0)
    mocker.patch('livecheck.main.asyncio.create_subprocess_exec', return_value=mock_async_proc)
    mock_update_checksum_metadata = mocker.patch('livecheck.main.update_checksum_metadata')
    await do_main(cat=cat,
                  ebuild_version=ebuild_version,
                  hash_date=hash_date,
                  hook_dir=hook_dir,
                  last_version=last_version,
                  pkg=pkg,
                  search_dir=search_dir,
                  settings=mock_settings,
                  top_hash=top_hash,
                  url=url)
    mock_update_checksum_metadata.assert_called_once_with(
        f'{cp}-{last_version}',
        url,
        str(search_dir),
        headers={'Referer': 'https://example.com'},
        params={'key': 'value'})
    mock_write.assert_called_once_with('abcdef1', encoding='utf-8')


@pytest.mark.asyncio
async def test_do_main_old_content_differs_with_gomodule_packages(mocker: MockerFixture,
                                                                  tmp_path: Path,
                                                                  mock_settings: Mock) -> None:
    cat = 'cat'
    pkg = 'pkg'
    ebuild_version = '1.0.0'
    last_version = '1.0.1'
    top_hash = 'abcdef1'
    hash_date = ''
    url = 'https://example.com'
    hook_dir = None
    search_dir = tmp_path
    cp = f'{cat}/{pkg}'
    ebuild_path = tmp_path / f'{cat}/{pkg}/{pkg}-1.0.0.ebuild'
    ebuild_path.parent.mkdir(parents=True)
    ebuild_path.write_text('SHA="1234567"\n', encoding='utf-8')
    mock_settings.auto_update_flag = True
    mock_settings.sha_sources = {}
    mock_settings.keep_old = {}
    mock_settings.git_flag = False
    mock_settings.gomodule_packages = {cp}
    mocker.patch('livecheck.main.remove_gomodule_url', return_value='Not the same content')
    mocker.patch('livecheck.main.get_old_sha', return_value='1234567')
    mocker.patch('livecheck.main.replace_date_in_ebuild', side_effect=lambda v, _, __: v)
    mocker.patch('livecheck.main.remove_leading_zeros', side_effect=lambda v: v)
    mocker.patch('livecheck.main.compare_versions', return_value=True)
    mocker.patch('livecheck.main.catpkg_catpkgsplit', return_value=(cp, cat, pkg, last_version))
    mocker.patch('livecheck.main.catpkgsplit2', return_value=(cat, pkg, last_version, 'r0'))
    mocker.patch('livecheck.main.str_version', side_effect=lambda v, _: v)
    mocker.patch('livecheck.main.digest_ebuild', return_value=True)
    mocker.patch('livecheck.main.get_fetch_map', new_callable=mocker.AsyncMock, return_value={})
    mocker.patch('livecheck.main.is_sha', return_value=True)
    mocker.patch('livecheck.main.get_aux',
                 new_callable=mocker.AsyncMock,
                 return_value=['https://homepage'])
    mock_async_proc = mocker.AsyncMock()
    mock_async_proc.wait = mocker.AsyncMock(return_value=0)
    mocker.patch('livecheck.main.asyncio.create_subprocess_exec', return_value=mock_async_proc)
    mocker.patch('livecheck.main.execute_hooks')
    mock_anyio_path_instance = mocker.AsyncMock()
    mock_anyio_path_instance.read_text = mocker.AsyncMock(
        side_effect=['SHA="1234567"\n', 'SHA="abcdef1"\n'])
    mock_anyio_path_instance.write_text = mocker.AsyncMock()
    mocker.patch('livecheck.main.AnyioPath', return_value=mock_anyio_path_instance)
    write_text_mock = mock_anyio_path_instance.write_text
    process_submodules_mock = mocker.patch('livecheck.main.process_submodules',
                                           side_effect=lambda *_, **__: 'SHA="abcdef1"\n')
    mocker.patch('livecheck.main.check_gomodule_requirements', return_value=True)
    mock_update_gomodule_ebuild = mocker.patch('livecheck.main.update_gomodule_ebuild')
    await do_main(cat=cat,
                  ebuild_version=ebuild_version,
                  hash_date=hash_date,
                  hook_dir=hook_dir,
                  last_version=last_version,
                  pkg=pkg,
                  search_dir=search_dir,
                  settings=mock_settings,
                  top_hash=top_hash,
                  url=url)
    assert mock_update_gomodule_ebuild.called
    assert write_text_mock.call_count >= 2
    assert process_submodules_mock.called


@pytest.mark.asyncio
async def test_do_main_old_content_differs_with_gomodule_packages_digest_false(
        mocker: MockerFixture, tmp_path: Path, mock_settings: Mock) -> None:
    cat = 'cat'
    pkg = 'pkg'
    ebuild_version = '1.0.0'
    last_version = '1.0.1'
    top_hash = 'abcdef1'
    hash_date = ''
    url = 'https://example.com'
    hook_dir = None
    search_dir = tmp_path
    cp = f'{cat}/{pkg}'
    ebuild_path = tmp_path / f'{cat}/{pkg}/{pkg}-1.0.0.ebuild'
    ebuild_path.parent.mkdir(parents=True)
    ebuild_path.write_text('SHA="1234567"\n', encoding='utf-8')
    mock_settings.auto_update_flag = True
    mock_settings.sha_sources = {}
    mock_settings.keep_old = {}
    mock_settings.git_flag = False
    mock_settings.keep_old_flag = True
    mock_settings.gomodule_packages = {cp}
    mocker.patch('livecheck.main.remove_gomodule_url', return_value='Not the same content')
    mocker.patch('livecheck.main.get_old_sha', return_value='1234567')
    mocker.patch('livecheck.main.replace_date_in_ebuild', side_effect=lambda v, _, __: v)
    mocker.patch('livecheck.main.remove_leading_zeros', side_effect=lambda v: v)
    mocker.patch('livecheck.main.compare_versions', return_value=True)
    mocker.patch('livecheck.main.catpkg_catpkgsplit', return_value=(cp, cat, pkg, last_version))
    mocker.patch('livecheck.main.catpkgsplit2', return_value=(cat, pkg, last_version, 'r0'))
    mocker.patch('livecheck.main.str_version', side_effect=lambda v, _: v)
    # digest_ebuild returns True for first call, False for second call
    mock_digest = mocker.patch('livecheck.main.digest_ebuild', side_effect=[True, True, False])
    mocker.patch('livecheck.main.get_fetch_map', new_callable=mocker.AsyncMock, return_value={})
    mocker.patch('livecheck.main.is_sha', return_value=True)
    mocker.patch('livecheck.main.get_aux',
                 new_callable=mocker.AsyncMock,
                 return_value=['https://homepage'])
    mock_async_proc = mocker.AsyncMock()
    mock_async_proc.wait = mocker.AsyncMock(return_value=0)
    mocker.patch('livecheck.main.asyncio.create_subprocess_exec', return_value=mock_async_proc)
    mocker.patch('livecheck.main.execute_hooks')
    # Simulate old_content != content
    mock_anyio_path_instance = mocker.AsyncMock()
    mock_anyio_path_instance.read_text = mocker.AsyncMock(
        side_effect=['SHA="1234567"\n', 'SHA="abcdef1"\n'])
    mock_anyio_path_instance.write_text = mocker.AsyncMock()
    mocker.patch('livecheck.main.AnyioPath', return_value=mock_anyio_path_instance)
    write_text_mock = mock_anyio_path_instance.write_text
    process_submodules_mock = mocker.patch('livecheck.main.process_submodules',
                                           side_effect=lambda *_, **__: 'SHA="abcdef1"\n')
    mocker.patch('livecheck.main.check_gomodule_requirements', return_value=True)
    mocker.patch('livecheck.main.update_gomodule_ebuild')
    with pytest.raises(UpdateError):
        await do_main(cat=cat,
                      ebuild_version=ebuild_version,
                      hash_date=hash_date,
                      hook_dir=hook_dir,
                      last_version=last_version,
                      pkg=pkg,
                      search_dir=search_dir,
                      settings=mock_settings,
                      top_hash=top_hash,
                      url=url)
    assert write_text_mock.call_count >= 2
    assert process_submodules_mock.called
    assert mock_digest.call_count == 3
    assert mock_digest.call_args_list[-1][0][0] == (
        f'{search_dir}/{cat}/{pkg}/{pkg}-{last_version}.ebuild')


@pytest.mark.asyncio
async def test_do_main_not_is_sha_and_cp_in_tag_name_functions(mocker: MockerFixture,
                                                               tmp_path: Path,
                                                               mock_settings: Mock) -> None:
    # Setup
    cat = 'cat'
    pkg = 'pkg'
    ebuild_version = '1.0.0'
    last_version = '1.0.1'
    top_hash = 'not-a-sha'
    hash_date = ''
    url = 'https://example.com'
    hook_dir = None
    search_dir = tmp_path
    cp = f'{cat}/{pkg}'
    ebuild_path = tmp_path / f'{cat}/{pkg}/{pkg}-1.0.0.ebuild'
    ebuild_path.parent.mkdir(parents=True)
    ebuild_path.write_text('SHA="1234567"\n', encoding='utf-8')
    mock_settings.auto_update_flag = True
    mock_settings.sha_sources = {}
    mock_settings.no_auto_update = set()
    mock_settings.keep_old = {}
    mock_settings.git_flag = False
    mocker.patch('livecheck.main.get_old_sha', return_value='')
    mocker.patch('livecheck.main.replace_date_in_ebuild', side_effect=lambda v, _, __: v)
    mocker.patch('livecheck.main.remove_leading_zeros', side_effect=lambda v: v)
    mocker.patch('livecheck.main.compare_versions', return_value=True)
    mocker.patch('livecheck.main.catpkg_catpkgsplit', return_value=(cp, cat, pkg, last_version))
    mocker.patch('livecheck.main.catpkgsplit2', return_value=(cat, pkg, last_version, 'r0'))
    mocker.patch('livecheck.main.str_version', side_effect=lambda v, _: v)
    mocker.patch('livecheck.main.digest_ebuild', return_value=True)
    mocker.patch('livecheck.main.get_fetch_map', new_callable=mocker.AsyncMock, return_value={})
    mocker.patch('livecheck.main.get_aux',
                 new_callable=mocker.AsyncMock,
                 return_value=['https://homepage'])
    mocker.patch('livecheck.main.process_submodules', side_effect=lambda *a, **_: a[1])
    mocker.patch('livecheck.main.execute_hooks')
    mock_anyio_path_instance = mocker.AsyncMock()
    mock_anyio_path_instance.read_text = mocker.AsyncMock(return_value='SHA="1234567"\n')
    mock_anyio_path_instance.write_text = mocker.AsyncMock()
    mocker.patch('livecheck.main.AnyioPath', return_value=mock_anyio_path_instance)
    mock_write = mock_anyio_path_instance.write_text
    mock_async_proc = mocker.AsyncMock()
    mock_async_proc.wait = mocker.AsyncMock(return_value=0)
    mocker.patch('livecheck.main.asyncio.create_subprocess_exec', return_value=mock_async_proc)
    mock_is_sha = mocker.patch('livecheck.main.is_sha', return_value=False)
    mocker.patch('livecheck.main.TAG_NAME_FUNCTIONS', {cp: lambda *_: 'tagged-sha'})
    await do_main(cat=cat,
                  ebuild_version=ebuild_version,
                  hash_date=hash_date,
                  hook_dir=hook_dir,
                  last_version=last_version,
                  pkg=pkg,
                  search_dir=search_dir,
                  settings=mock_settings,
                  top_hash=top_hash,
                  url=url)
    mock_is_sha.assert_called_with(top_hash)
    mock_write.assert_called_once_with('tagged-sha', encoding='utf-8')


@pytest.mark.asyncio
async def test_do_main_git_mv_nonzero_returncode(mocker: MockerFixture, tmp_path: Path,
                                                 mock_settings: Mock) -> None:
    cat = 'cat'
    pkg = 'pkg'
    ebuild_version = '1.0.0'
    last_version = '1.0.1'
    top_hash = 'abcdef1'
    hash_date = ''
    url = 'https://example.com'
    hook_dir = None
    search_dir = tmp_path
    cp = f'{cat}/{pkg}'
    ebuild_path = tmp_path / f'{cat}/{pkg}/{pkg}-1.0.0.ebuild'
    ebuild_path.parent.mkdir(parents=True)
    ebuild_path.write_text('SHA="1234567"\n', encoding='utf-8')
    mock_settings.sha_sources = {}
    mock_settings.auto_update_flag = True
    mock_settings.keep_old = {cp: True}
    mock_settings.git_flag = True
    mocker.patch('livecheck.main.get_old_sha', return_value='1234567')
    mocker.patch('livecheck.main.replace_date_in_ebuild', side_effect=lambda v, _, __: v)
    mocker.patch('livecheck.main.remove_leading_zeros', side_effect=lambda v: v)
    mocker.patch('livecheck.main.compare_versions', return_value=True)
    mocker.patch('livecheck.main.catpkg_catpkgsplit', return_value=(cp, cat, pkg, last_version))
    mocker.patch('livecheck.main.catpkgsplit2', return_value=(cat, pkg, last_version, 'r0'))
    mocker.patch('livecheck.main.str_version', side_effect=lambda v, _: v)
    mocker.patch('livecheck.main.digest_ebuild', return_value=True)
    mocker.patch('livecheck.main.get_fetch_map', new_callable=mocker.AsyncMock, return_value={})
    mocker.patch('livecheck.main.is_sha', return_value=True)
    mocker.patch('livecheck.main.process_submodules', side_effect=lambda *a, **_: a[1])
    mocker.patch('livecheck.main.execute_hooks')
    mock_anyio_path_instance = mocker.AsyncMock()
    mock_anyio_path_instance.read_text = mocker.AsyncMock(return_value='SHA="1234567"\n')
    mock_anyio_path_instance.write_text = mocker.AsyncMock()
    mocker.patch('livecheck.main.AnyioPath', return_value=mock_anyio_path_instance)
    mocker.patch('livecheck.main.get_aux',
                 new_callable=mocker.AsyncMock,
                 return_value=['https://homepage'])
    _patch_main_resolved_executables(mocker)
    mock_async_proc = mocker.AsyncMock()
    mock_async_proc.wait = mocker.AsyncMock(return_value=1)
    mocker.patch('livecheck.main.asyncio.create_subprocess_exec', return_value=mock_async_proc)
    mock_log = mocker.patch('livecheck.main.log')
    with pytest.raises(UpdateError):
        await do_main(cat=cat,
                      ebuild_version=ebuild_version,
                      hash_date=hash_date,
                      hook_dir=hook_dir,
                      last_version=last_version,
                      pkg=pkg,
                      search_dir=search_dir,
                      settings=mock_settings,
                      top_hash=top_hash,
                      url=url)
    mock_log.error.assert_any_call('Error moving `%s` to `%s`.', mocker.ANY, mocker.ANY)


@pytest.mark.asyncio
async def test_do_main_ebuild_digest_nonzero_skips_git_add(mocker: MockerFixture, tmp_path: Path,
                                                           mock_settings: Mock) -> None:
    cat = 'cat'
    pkg = 'pkg'
    ebuild_version = '1.0.0'
    last_version = '1.0.1'
    top_hash = 'abcdef1'
    hash_date = ''
    url = 'https://example.com'
    hook_dir = None
    search_dir = tmp_path
    cp = f'{cat}/{pkg}'
    ebuild_path = tmp_path / f'{cat}/{pkg}/{pkg}-1.0.0.ebuild'
    ebuild_path.parent.mkdir(parents=True)
    ebuild_path.write_text('SHA="1234567"\n', encoding='utf-8')
    mock_settings.sha_sources = {}
    mock_settings.auto_update_flag = True
    mock_settings.keep_old = {cp: True}
    mock_settings.git_flag = True
    mocker.patch('livecheck.main.get_old_sha', return_value='1234567')
    mocker.patch('livecheck.main.replace_date_in_ebuild', side_effect=lambda v, _, __: v)
    mocker.patch('livecheck.main.remove_leading_zeros', side_effect=lambda v: v)
    mocker.patch('livecheck.main.compare_versions', return_value=True)
    mocker.patch('livecheck.main.catpkg_catpkgsplit', return_value=(cp, cat, pkg, last_version))
    mocker.patch('livecheck.main.catpkgsplit2', return_value=(cat, pkg, last_version, 'r0'))
    mocker.patch('livecheck.main.str_version', side_effect=lambda v, _: v)
    mocker.patch('livecheck.main.get_fetch_map', new_callable=mocker.AsyncMock, return_value={})
    mocker.patch('livecheck.main.is_sha', return_value=True)
    mocker.patch('livecheck.main.process_submodules', side_effect=lambda *a, **_: a[1])
    mock_execute_hooks = mocker.patch('livecheck.main.execute_hooks')
    mock_anyio_path_instance = mocker.AsyncMock()
    mock_anyio_path_instance.read_text = mocker.AsyncMock(return_value='SHA="1234567"\n')
    mock_anyio_path_instance.write_text = mocker.AsyncMock()
    mocker.patch('livecheck.main.AnyioPath', return_value=mock_anyio_path_instance)
    mocker.patch('livecheck.main.get_aux',
                 new_callable=mocker.AsyncMock,
                 return_value=['https://homepage'])
    _patch_main_resolved_executables(mocker)
    call_count = 0

    def fake_create_subprocess(*args: Any, **kwargs: Any) -> Any:
        nonlocal call_count
        exe = str(args[0]).rsplit('/', maxsplit=1)[-1]
        mock_proc = mocker.AsyncMock()
        if exe == 'git' and len(args) > 1 and args[1] == 'mv':
            mock_proc.wait = mocker.AsyncMock(return_value=0)
            return mock_proc
        if exe == 'ebuild':
            mock_proc.wait = mocker.AsyncMock(return_value=1)
            return mock_proc
        if exe == 'git' and len(args) > 1 and args[1] == 'add':
            call_count += 1
            mock_proc.wait = mocker.AsyncMock(return_value=0)
            return mock_proc
        mock_proc.wait = mocker.AsyncMock(return_value=0)
        return mock_proc

    mocker.patch('livecheck.main.asyncio.create_subprocess_exec',
                 side_effect=fake_create_subprocess)
    mocker.patch('livecheck.main.digest_ebuild', return_value=True)
    await do_main(cat=cat,
                  ebuild_version=ebuild_version,
                  hash_date=hash_date,
                  hook_dir=hook_dir,
                  last_version=last_version,
                  pkg=pkg,
                  search_dir=search_dir,
                  settings=mock_settings,
                  top_hash=top_hash,
                  url=url)
    assert call_count == 0
    mock_execute_hooks.assert_called()


@pytest.mark.asyncio
async def test_process_submodules_no_submodules(mocker: MockerFixture) -> None:
    mock_submodules = mocker.patch('livecheck.main.SUBMODULES', autospec=True)
    mock_submodules.__contains__.return_value = False
    result = await process_submodules('foo', 'ref', 'some content', 'https://github.com/org/repo')
    assert result == 'some content'


@pytest.mark.asyncio
async def test_process_submodules_github_repo(mocker: MockerFixture) -> None:
    mocker.patch('livecheck.main.SUBMODULES', {'foo': [('subdir', 'SOME_SHA')]})
    mock_get_content = mocker.patch('livecheck.main.get_content')
    mock_get_content.return_value = mocker.Mock(json=lambda: {'sha': 'deadbeef'})
    contents = 'SOME_SHA="old_sha"\n'
    repo_uri = 'https://api.github.com/repos/org/repo'
    mocker.patch('livecheck.main.urlparse', return_value=mocker.Mock(path='/org/repo'))
    result = await process_submodules('foo', 'main', contents, repo_uri)
    assert result == 'SOME_SHA="deadbeef"\n'


@pytest.mark.asyncio
async def test_process_submodules_non_github_repo(mocker: MockerFixture) -> None:
    mock_submodules = mocker.patch('livecheck.main.SUBMODULES', autospec=True)
    mock_get_content = mocker.patch('livecheck.main.get_content')
    mock_submodules.__contains__.return_value = True
    mock_submodules.__getitem__.return_value = ['submodule-dir']
    mock_get_content.return_value = mocker.Mock(json=lambda: {'sha': 'cafebabe'})
    contents = 'SUBMODULE_DIR_SHA="old_sha"\n'
    repo_uri = 'https://gitlab.com/org/repo'
    mocker.patch('livecheck.main.urlparse', return_value=mocker.Mock(path='/org/repo'))
    result = await process_submodules('foo', 'main', contents, repo_uri)
    assert result == 'SUBMODULE_DIR_SHA="cafebabe"\n'


@pytest.mark.asyncio
async def test_process_submodules_multiple_items(mocker: MockerFixture) -> None:
    mock_submodules = mocker.patch('livecheck.main.SUBMODULES', autospec=True)
    mock_get_content = mocker.patch('livecheck.main.get_content')
    mock_submodules.__contains__.return_value = True
    mock_submodules.__getitem__.return_value = [('sub1', 'SHA1'), 'sub2']
    mock_get_content.side_effect = [
        mocker.Mock(json=lambda: {'sha': 'sha1'}),
        mocker.Mock(json=lambda: {'sha': 'sha2'})
    ]
    contents = 'SHA1="old_sha1"\nSUB2_SHA="old_sha2"\n'
    repo_uri = 'https://api.github.com/repos/org/repo'
    mocker.patch('livecheck.main.urlparse', return_value=mocker.Mock(path='/org/repo'))
    result = await process_submodules('foo', 'main', contents, repo_uri)
    assert result == 'SHA1="sha1"\nSUB2_SHA="sha2"\n'


@pytest.mark.asyncio
async def test_process_submodules_get_content_not_ok_tuple_item(mocker: MockerFixture) -> None:
    mocker.patch('livecheck.main.SUBMODULES', {'foo': [('subdir', 'SOME_SHA')]})
    mock_get_content = mocker.patch('livecheck.main.get_content')
    mock_response = mocker.Mock(ok=False)
    mock_get_content.return_value = mock_response
    contents = 'SOME_SHA="old_sha"\n'
    repo_uri = 'https://api.github.com/repos/org/repo'
    mocker.patch('livecheck.main.urlparse', return_value=mocker.Mock(path='/org/repo'))
    result = await process_submodules('foo', 'main', contents, repo_uri)
    assert result == contents


@pytest.mark.asyncio
async def test_process_submodules_sha_matches_no_replacement(mocker: MockerFixture) -> None:
    mocker.patch('livecheck.main.SUBMODULES', {'foo': [('subdir', 'SOME_SHA')]})
    mock_get_content = mocker.patch('livecheck.main.get_content')
    mock_get_content.return_value = mocker.Mock(ok=True, json=lambda: {'sha': 'same_sha'})
    contents = 'SOME_SHA="same_sha"\n'
    repo_uri = 'https://api.github.com/repos/org/repo'
    mocker.patch('livecheck.main.urlparse', return_value=mocker.Mock(path='/org/repo'))
    result = await process_submodules('foo', 'main', contents, repo_uri)
    assert result == contents


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ('src_uri', 'is_gist_ret', 'is_github_ret', 'is_sourcehut_ret', 'is_pypi_ret',
     'is_jetbrains_ret', 'is_gitlab_ret', 'is_package_ret', 'is_pecl_ret', 'is_metacpan_ret',
     'is_rubygems_ret', 'is_sourceforge_ret', 'is_bitbucket_ret', 'expected'),
    [('https://gist.github.com/foo/bar', True, False, False, False, False, False, False, False,
      False, False, False, False, ('', 'sha', 'date', 'https://gist.github.com/foo/bar')),
     ('https://github.com/foo/bar', False, True, False, False, False, False, False, False, False,
      False, False, False, ('ver', 'sha', 'date', 'https://github.com/foo/bar')),
     ('https://git.sr.ht/~foo/bar', False, False, True, False, False, False, False, False, False,
      False, False, False, ('ver', 'sha', 'date', 'https://git.sr.ht/~foo/bar')),
     ('https://pypi.org/project/foo', False, False, False, True, False, False, False, False, False,
      False, False, False, ('ver', '', '', 'url')),
     ('https://jetbrains.com/foo', False, False, False, False, True, False, False, False, False,
      False, False, False, ('ver', '', '', 'https://jetbrains.com/foo')),
     ('https://gitlab.com/foo/bar', False, False, False, False, False, True, False, False, False,
      False, False, False, ('ver', 'sha', 'date', 'https://gitlab.com/foo/bar')),
     ('https://example.com/package', False, False, False, False, False, False, True, False, False,
      False, False, False, ('ver', '', '', 'https://example.com/package')),
     ('https://pecl.php.net/package/foo', False, False, False, False, False, False, False, True,
      False, False, False, False, ('ver', '', '', 'https://pecl.php.net/package/foo')),
     ('https://metacpan.org/release/foo', False, False, False, False, False, False, False, False,
      True, False, False, False, ('ver', '', '', 'https://metacpan.org/release/foo')),
     ('https://rubygems.org/gems/foo', False, False, False, False, False, False, False, False,
      False, True, False, False, ('ver', '', '', 'https://rubygems.org/gems/foo')),
     ('https://sourceforge.net/projects/foo', False, False, False, False, False, False, False,
      False, False, False, True, False, ('ver', '', '', 'https://sourceforge.net/projects/foo')),
     ('https://bitbucket.org/foo/bar', False, False, False, False, False, False, False, False,
      False, False, False, True, ('ver', 'sha', 'date', 'https://bitbucket.org/foo/bar')),
     ('https://unknown.org/foo/bar', False, False, False, False, False, False, False, False, False,
      False, False, False, ('', '', '', 'https://unknown.org/foo/bar')),
     ('not_a_url', False, False, False, False, False, False, False, False, False, False, False,
      False, ('', '', '', 'not_a_url'))])
async def test_parse_url_variants(mocker: MockerFixture, src_uri: str, is_gist_ret: bool,
                                  is_github_ret: bool, is_sourcehut_ret: bool, is_pypi_ret: bool,
                                  is_jetbrains_ret: bool, is_gitlab_ret: bool, is_package_ret: bool,
                                  is_pecl_ret: bool, is_metacpan_ret: bool, is_rubygems_ret: bool,
                                  is_sourceforge_ret: bool, is_bitbucket_ret: bool,
                                  expected: tuple[str, str, str, str]) -> None:
    mocker.patch('livecheck.main.is_pypi', return_value=is_pypi_ret)
    mocker.patch('livecheck.main.is_jetbrains', return_value=is_jetbrains_ret)
    mocker.patch('livecheck.main.is_package', return_value=is_package_ret)
    mocker.patch('livecheck.main.is_metacpan', return_value=is_metacpan_ret)
    mocker.patch('livecheck.main.is_sourceforge', return_value=is_sourceforge_ret)

    if src_uri == 'not_a_url':
        mocker.patch('livecheck.main.urlparse', return_value=mocker.Mock(hostname=None, path=''))
    else:
        mocker.patch('livecheck.main.urlparse',
                     return_value=mocker.Mock(hostname='host', path='/foo/bar'))

    mocker.patch('livecheck.main.get_latest_gist_package', return_value=('sha', 'date'))
    mocker.patch('livecheck.main.get_latest_github', return_value=('ver', 'sha', 'date'))
    mocker.patch('livecheck.main.get_latest_sourcehut', return_value=('ver', 'sha', 'date'))
    mocker.patch('livecheck.main.get_latest_pypi_package', return_value=('ver', 'url'))
    mocker.patch('livecheck.main.get_latest_jetbrains_package', return_value='ver')
    mocker.patch('livecheck.main.get_latest_gitlab', return_value=('ver', 'sha', 'date'))
    mocker.patch('livecheck.main.get_latest_package', return_value='ver')
    mocker.patch('livecheck.main.get_latest_pecl_package', return_value='ver')
    mocker.patch('livecheck.main.get_latest_metacpan_package', return_value='ver')
    mocker.patch('livecheck.main.get_latest_rubygems_package', return_value='ver')
    mocker.patch('livecheck.main.get_latest_sourceforge_package', return_value='ver')
    mocker.patch('livecheck.main.get_latest_bitbucket', return_value=('ver', 'sha', 'date'))
    mock_log_unhandled = mocker.patch('livecheck.main.log_unhandled_pkg')

    settings = mocker.Mock()
    ebuild = 'cat/pkg-1.0.0'
    force_sha = False

    result = await parse_url(src_uri, ebuild, settings, force_sha=force_sha)
    assert result == expected

    if not any((is_gist_ret, is_github_ret, is_sourcehut_ret, is_pypi_ret, is_jetbrains_ret,
                is_gitlab_ret, is_package_ret, is_pecl_ret, is_metacpan_ret, is_rubygems_ret,
                is_sourceforge_ret, is_bitbucket_ret)) and src_uri != 'not_a_url':
        mock_log_unhandled.assert_called_once_with(ebuild, src_uri)
    else:
        mock_log_unhandled.assert_not_called()


@pytest.mark.asyncio
async def test_parse_url_dispatches_to_nuget(mocker: MockerFixture) -> None:
    mocker.patch('livecheck.main.is_pypi', return_value=False)
    mocker.patch('livecheck.main.is_nuget', return_value=True)
    mocker.patch('livecheck.main.urlparse',
                 return_value=mocker.Mock(hostname='api.nuget.org', path='/v3-flatcontainer/foo'))
    nuget_call = mocker.patch('livecheck.main.get_latest_nuget_package',
                              return_value=('1.2.3', 'https://api.nuget.org/.../foo.1.2.3.nupkg'))
    settings = mocker.Mock()
    last_version, top_hash, hash_date, url = await parse_url(
        'https://api.nuget.org/v3-flatcontainer/foo/index.json',
        'cat/pkg-1.0.0',
        settings,
        force_sha=False)
    assert last_version == '1.2.3'
    assert not top_hash
    assert not hash_date
    assert url == 'https://api.nuget.org/.../foo.1.2.3.nupkg'
    nuget_call.assert_awaited_once()


@pytest.mark.asyncio
async def test_parse_metadata_no_metadata_file(tmp_path: Path, mocker: MockerFixture) -> None:
    repo_root = tmp_path
    ebuild = 'cat/pkg-1.0.0'
    settings = mocker.Mock()
    result = await parse_metadata(str(repo_root), ebuild, settings)
    assert result == ('', '', '', '')


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ('attrib_type', 'get_latest_meta_func', 'get_latest_meta_return', 'expected'),
    [('github', 'get_latest_github_metadata', ('latest_version', 'top_hash'),
      ('latest_version', 'top_hash', '', 'https://github.com/github')),
     ('sourcehut', 'get_latest_sourcehut_metadata', 'latest_version',
      ('latest_version', '', '', '')),
     ('bitbucket', 'get_latest_bitbucket_metadata', ('latest_version', 'top_hash'),
      ('latest_version', 'top_hash', '', 'https://bitbucket.org/bitbucket')),
     ('gitlab', 'get_latest_gitlab_metadata', ('latest_version', 'top_hash'),
      ('latest_version', 'top_hash', '', '')),
     ('metacpan', 'get_latest_metacpan_metadata', 'latest_version', ('latest_version', '', '', '')),
     ('pecl', 'get_latest_pecl_metadata', 'latest_version', ('latest_version', '', '', '')),
     ('rubygems', 'get_latest_rubygems_metadata', 'latest_version', ('latest_version', '', '', '')),
     ('sourceforge', 'get_latest_sourceforge_metadata', 'latest_version',
      ('latest_version', '', '', '')),
     ('pypi', 'get_latest_pypi_metadata', ('latest_version', 'url'),
      ('latest_version', '', '', 'url')),
     ('pypi', 'get_latest_pypi_metadata', ('', 'url'), ('', '', '', '')),
     ('nuget', 'get_latest_nuget_metadata', ('latest_version', 'url'),
      ('latest_version', '', '', 'url'))])
async def test_parse_metadata_cases(attrib_type: str, get_latest_meta_func: str,
                                    get_latest_meta_return: str, expected: tuple[str, ...],
                                    tmp_path: Path, mocker: MockerFixture) -> None:
    mock_get_latest_meta = mocker.patch(f'livecheck.main.{get_latest_meta_func}',
                                        return_value=get_latest_meta_return)
    mock_et_parse = mocker.patch('livecheck.main.ET.parse')
    repo_root = tmp_path
    cat_dir = tmp_path / 'cat' / 'pkg'
    cat_dir.mkdir(parents=True)
    metadata_file = cat_dir / 'metadata.xml'
    metadata_file.write_text('<pkgmetadata></pkgmetadata>', encoding='utf-8')
    ebuild = 'cat/pkg-1.0.0'
    settings = mocker.Mock()
    remote_id_element1 = mocker.Mock()
    remote_id_element1.tag = 'remote-id'
    remote_id_element1.text = attrib_type
    remote_id_element1.attrib = {'type': attrib_type}
    upstream_element1 = [remote_id_element1]
    mock_root = mocker.Mock()
    mock_root.findall.return_value = [upstream_element1]
    mock_et_parse.return_value.getroot.return_value = mock_root
    result = await parse_metadata(str(repo_root), ebuild, settings)
    assert result == expected
    if attrib_type == 'gitlab':
        mock_get_latest_meta.assert_called_once_with(attrib_type, attrib_type, ebuild, settings)
    else:
        mock_get_latest_meta.assert_called_once_with(attrib_type, ebuild, settings)


@pytest.mark.asyncio
async def test_parse_metadata_parse_error(mocker: MockerFixture, tmp_path: Path) -> None:
    mock_et_parse = mocker.patch('livecheck.main.ET.parse')
    mock_et_parse.side_effect = ET.ParseError('Parse error')
    repo_root = tmp_path
    cat_dir = tmp_path / 'cat' / 'pkg'
    cat_dir.mkdir(parents=True)
    metadata_file = cat_dir / 'metadata.xml'
    metadata_file.write_text('<pkgmetadata></pkgmetadata>', encoding='utf-8')
    ebuild = 'cat/pkg-1.0.0'
    settings = mocker.Mock()
    result = await parse_metadata(str(repo_root), ebuild, settings)
    assert result == ('', '', '', '')


@pytest.mark.asyncio
async def test_parse_metadata_root_none(mocker: MockerFixture, tmp_path: Path) -> None:
    mock_et_parse = mocker.patch('livecheck.main.ET.parse')
    mock_et_parse.return_value.getroot.return_value = None
    repo_root = tmp_path
    cat_dir = tmp_path / 'cat' / 'pkg'
    cat_dir.mkdir(parents=True)
    metadata_file = cat_dir / 'metadata.xml'
    metadata_file.write_text('<pkgmetadata></pkgmetadata>', encoding='utf-8')
    ebuild = 'cat/pkg-1.0.0'
    settings = mocker.Mock()
    result = await parse_metadata(str(repo_root), ebuild, settings)
    assert result == ('', '', '', '')


@pytest.mark.asyncio
async def test_parse_metadata_no_remote_id(mocker: MockerFixture, tmp_path: Path) -> None:
    mock_et_parse = mocker.patch('livecheck.main.ET.parse')
    repo_root = tmp_path
    cat_dir = tmp_path / 'cat' / 'pkg'
    cat_dir.mkdir(parents=True)
    metadata_file = cat_dir / 'metadata.xml'
    metadata_file.write_text('<pkgmetadata></pkgmetadata>', encoding='utf-8')
    ebuild = 'cat/pkg-1.0.0'
    settings = mocker.Mock()
    remote_id_element1 = mocker.Mock()
    remote_id_element1.tag = 'remote-id'
    remote_id_element1.text = ''
    remote_id_element1.attrib = {}
    upstream_element1 = [remote_id_element1]
    mock_root = mocker.Mock()
    mock_root.findall.return_value = [upstream_element1]
    mock_et_parse.return_value.getroot.return_value = mock_root
    result = await parse_metadata(str(repo_root), ebuild, settings)
    assert result == ('', '', '', '')


@pytest.mark.asyncio
async def test_parse_metadata_no_remote_id2(mocker: MockerFixture, tmp_path: Path) -> None:
    mock_et_parse = mocker.patch('livecheck.main.ET.parse')
    repo_root = tmp_path
    cat_dir = tmp_path / 'cat' / 'pkg'
    cat_dir.mkdir(parents=True)
    metadata_file = cat_dir / 'metadata.xml'
    metadata_file.write_text('<pkgmetadata></pkgmetadata>', encoding='utf-8')
    ebuild = 'cat/pkg-1.0.0'
    settings = mocker.Mock()
    remote_id_element1 = mocker.Mock()
    remote_id_element1.tag = 'remote-id2'
    remote_id_element1.text = ''
    remote_id_element1.attrib = {}
    upstream_element1 = [remote_id_element1]
    mock_root = mocker.Mock()
    mock_root.findall.return_value = [upstream_element1]
    mock_et_parse.return_value.getroot.return_value = mock_root
    result = await parse_metadata(str(repo_root), ebuild, settings)
    assert result == ('', '', '', '')


@pytest.mark.parametrize(
    ('cp', 'expected'),
    [
        ('cat/pkg:slot:-1.2.3', ('cat/pkg-1.2.3', 'slot')),
        ('dev-libs/foo:main:-2.0.0', ('dev-libs/foo-2.0.0', 'main')),
        ('sys-apps/bar:0:-3.4.5', ('sys-apps/bar-3.4.5', '0')),
        ('cat/pkg-1.2.3', ('cat/pkg-1.2.3', '')),  # no match, returns as is
        ('cat/pkg:slot:1.2.3', ('cat/pkg:slot:1.2.3', '')),  # wrong format, returns as is
        ('cat/pkg:-1.2.3', ('cat/pkg:-1.2.3', '')),  # wrong format, returns as is
        ('cat/pkg:slot:-', ('cat/pkg-', 'slot'))  # version is empty
    ])
def test_extract_restrict_version(cp: str, expected: tuple[str, str]) -> None:
    assert extract_restrict_version(cp) == expected


@pytest.fixture
def mock_settings2(mocker: MockerFixture) -> Any:
    settings = mocker.Mock()
    settings.type_packages = {}
    settings.sync_version = {}
    settings.custom_livechecks = {}
    settings.branches = {}
    settings.progress_flag = False
    settings.restrict_version_process = None
    return settings


@pytest.fixture
def fake_repo(tmp_path: Path) -> Path:
    repo_root = tmp_path / 'repo'
    ebuild_dir = repo_root / 'cat' / 'pkg'
    ebuild_dir.mkdir(parents=True)
    ebuild_file = ebuild_dir / 'pkg-1.0.0.ebuild'
    ebuild_file.write_text('EAPI=8\nSRC_URI="https://example.com/pkg-1.0.0.tar.gz"\n',
                           encoding='utf-8')
    return repo_root


@pytest.mark.asyncio
async def test_get_props_basic_yields(mocker: MockerFixture, fake_repo: Path,
                                      mock_settings2: Mock) -> None:
    mocker.patch('livecheck.main.get_highest_matches', return_value=['cat/pkg-1.0.0'])
    mocker.patch('livecheck.main.catpkg_catpkgsplit',
                 return_value=('cat/pkg', 'cat', 'pkg', '1.0.0'))
    mocker.patch('livecheck.main.get_src_uris',
                 return_value=('https://example.com/pkg-1.0.0.tar.gz',))
    mocker.patch('livecheck.main.get_egit_repo', return_value=('', ''))
    mocker.patch('livecheck.main.get_old_sha', return_value='')
    mocker.patch('livecheck.main.catpkgsplit2', return_value=('cat', 'pkg', '1.0.0', 'r0'))
    mocker.patch('livecheck.main.compare_versions', return_value=True)
    mocker.patch('livecheck.main.remove_leading_zeros', side_effect=lambda v: v)
    mocker.patch('livecheck.main.get_aux',
                 new_callable=mocker.AsyncMock,
                 return_value=['https://homepage'])
    mock_log = mocker.patch('livecheck.main.log')
    mocker.patch('livecheck.main.parse_url',
                 side_effect=[('', '', '', ''),
                              ('ver', 'sha', 'date', 'https://example.com/pkg-1.0.0.tar.gz')])
    results = await get_props(search_dir=fake_repo,
                              repo_root=fake_repo,
                              settings=mock_settings2,
                              names=['cat/pkg'],
                              exclude=[])
    assert results == [('cat', 'pkg', '1.0.0', 'ver', 'sha', 'date',
                        'https://example.com/pkg-1.0.0.tar.gz')]
    assert not any(call.args[0].startswith('Progress:') for call in mock_log.info.call_args_list)


@pytest.mark.asyncio
@pytest.mark.parametrize('parallel', [1, 3])
@pytest.mark.parametrize('failed_package', ['first', 'second', 'third'])
async def test_get_props_continues_after_detection_failure(mocker: MockerFixture, tmp_path: Path,
                                                           caplog: LogCaptureFixture, parallel: int,
                                                           failed_package: str) -> None:
    packages = ('first', 'second', 'third')
    settings = LivecheckSettings(progress_flag=True,
                                 type_packages={f'cat/{pkg}': 'davinci'
                                                for pkg in packages})
    mocker.patch('livecheck.main.get_highest_matches',
                 return_value=[f'cat/{pkg}-1.0' for pkg in packages])
    mocker.patch('livecheck.main.get_src_uris', return_value=())
    mocker.patch('livecheck.main.get_egit_repo', return_value=('', ''))
    valid_response = mocker.Mock()
    valid_response.json.return_value = {'linux': {'major': 2, 'minor': 0, 'releaseNum': 0}}
    invalid_response = mocker.Mock()
    invalid_response.json.return_value = {}
    fetch = mocker.patch('livecheck.special.davinci.get_content',
                         side_effect=lambda url: invalid_response
                         if url.endswith(f'/{failed_package}/linux') else valid_response)

    with caplog.at_level(logging.INFO):
        results = await get_props(tmp_path,
                                  tmp_path,
                                  settings, [f'cat/{pkg}' for pkg in packages],
                                  parallel=parallel)

    assert results == [('cat', pkg, '1.0', '2.0', '', '', '') for pkg in packages
                       if pkg != failed_package]
    assert fetch.await_count == 3
    assert 'Progress: 3/3 packages checked.' in caplog.messages
    assert any(record.levelno == logging.ERROR and f'cat/{failed_package}-1.0' in record.message
               and record.exc_info is not None for record in caplog.records)


@pytest.mark.asyncio
async def test_get_props_propagates_cancellation(mocker: MockerFixture, tmp_path: Path) -> None:
    mocker.patch('livecheck.main.get_highest_matches', return_value=['cat/pkg-1.0'])
    mocker.patch('livecheck.main.get_src_uris', side_effect=asyncio.CancelledError)

    with pytest.raises(asyncio.CancelledError):
        await get_props(tmp_path, tmp_path, LivecheckSettings(), ['cat/pkg'])


@pytest.mark.asyncio
async def test_get_props_reports_stalled_package(mocker: MockerFixture, fake_repo: Path,
                                                 mock_settings2: Mock) -> None:
    mocker.patch('livecheck.main.STALL_REPORT_INTERVAL', 0.01)
    mocker.patch('livecheck.main.get_highest_matches', return_value=['cat/pkg-1.0.0'])
    mocker.patch('livecheck.main.catpkg_catpkgsplit',
                 return_value=('cat/pkg', 'cat', 'pkg', '1.0.0'))

    async def _slow_src_uri(*_: Any, **__: Any) -> tuple[str, ...]:
        await asyncio.sleep(0.05)
        return ()

    mocker.patch('livecheck.main.get_src_uris', side_effect=_slow_src_uri)
    mocker.patch('livecheck.main.get_egit_repo', return_value=('', ''))
    mocker.patch('livecheck.main.get_aux', new_callable=mocker.AsyncMock, return_value=[''])
    mocker.patch('livecheck.main.parse_url', return_value=('', '', '', ''))
    mocker.patch('livecheck.main.parse_metadata', return_value=('', '', '', ''))
    mocker.patch('livecheck.main.get_latest_repology', return_value='')
    mocker.patch('livecheck.main.get_latest_directory_package', return_value=('', ''))
    mock_log = mocker.patch('livecheck.main.log')
    await get_props(search_dir=fake_repo,
                    repo_root=fake_repo,
                    settings=mock_settings2,
                    names=['cat/pkg'],
                    exclude=[])
    assert any('Still waiting on' in call.args[0] for call in mock_log.warning.call_args_list)
    assert any('cat/pkg-1.0.0' in call.args[3] for call in mock_log.warning.call_args_list)


@pytest.mark.asyncio
async def test_get_props_watchdog_ignores_finished_checks(mocker: MockerFixture, fake_repo: Path,
                                                          mock_settings2: Mock) -> None:
    async def _yielding_src_uri(*_: Any, **__: Any) -> tuple[str, ...]:
        await asyncio.sleep(0)
        return ()

    mocker.patch('livecheck.main.STALL_REPORT_INTERVAL', 0)
    mocker.patch('livecheck.main.get_highest_matches', return_value=['cat/pkg-1.0.0'])
    mocker.patch('livecheck.main.catpkg_catpkgsplit',
                 return_value=('cat/pkg', 'cat', 'pkg', '1.0.0'))
    mocker.patch('livecheck.main.get_src_uris', side_effect=_yielding_src_uri)
    mocker.patch('livecheck.main.get_egit_repo', return_value=('', ''))
    mocker.patch('livecheck.main.get_aux', new_callable=mocker.AsyncMock, return_value=[''])
    mocker.patch('livecheck.main.parse_url', return_value=('', '', '', ''))
    mocker.patch('livecheck.main.parse_metadata', return_value=('', '', '', ''))
    mocker.patch('livecheck.main.get_latest_repology', return_value='')
    mocker.patch('livecheck.main.get_latest_directory_package', return_value=('', ''))
    mock_log = mocker.patch('livecheck.main.log')
    assert await get_props(search_dir=fake_repo,
                           repo_root=fake_repo,
                           settings=mock_settings2,
                           names=['cat/pkg'],
                           exclude=[]) == []
    assert all(call.args[1] == 1 for call in mock_log.warning.call_args_list)


@pytest.mark.asyncio
async def test_get_props_logs_progress_when_enabled(mocker: MockerFixture, fake_repo: Path,
                                                    mock_settings2: Mock) -> None:
    mock_settings2.progress_flag = True
    mocker.patch('livecheck.main.get_highest_matches', return_value=['cat/pkg-1.0.0'])
    mocker.patch('livecheck.main.catpkg_catpkgsplit',
                 return_value=('cat/pkg', 'cat', 'pkg', '1.0.0'))
    mocker.patch('livecheck.main.get_src_uris',
                 return_value=('https://example.com/pkg-1.0.0.tar.gz',))
    mocker.patch('livecheck.main.get_egit_repo', return_value=('', ''))
    mocker.patch('livecheck.main.get_old_sha', return_value='')
    mocker.patch('livecheck.main.catpkgsplit2', return_value=('cat', 'pkg', '1.0.0', 'r0'))
    mocker.patch('livecheck.main.compare_versions', return_value=True)
    mocker.patch('livecheck.main.remove_leading_zeros', side_effect=lambda v: v)
    mocker.patch('livecheck.main.get_aux',
                 new_callable=mocker.AsyncMock,
                 return_value=['https://homepage'])
    mock_log = mocker.patch('livecheck.main.log')
    mocker.patch('livecheck.main.parse_url',
                 side_effect=[('', '', '', ''),
                              ('ver', 'sha', 'date', 'https://example.com/pkg-1.0.0.tar.gz')])
    results = await get_props(search_dir=fake_repo,
                              repo_root=fake_repo,
                              settings=mock_settings2,
                              names=['cat/pkg'],
                              exclude=[])
    assert results == [('cat', 'pkg', '1.0.0', 'ver', 'sha', 'date',
                        'https://example.com/pkg-1.0.0.tar.gz')]
    mock_log.info.assert_any_call('Progress: %d/%d packages checked.', 1, 1)


@pytest.mark.asyncio
async def test_get_props_restrict_version_sets_process_prefix(mocker: MockerFixture,
                                                              fake_repo: Path,
                                                              mock_settings2: Mock) -> None:
    prefix = '1'
    seen_prefixes: list[str | None] = []

    def fake_parse_url(_: str, __: str, settings: Mock,
                       force_sha: bool) -> tuple[str, str, str, str]:
        assert force_sha is False
        seen_prefixes.append(settings.restrict_version_process)
        return '1.1.0', '', '', ''

    mocker.patch('livecheck.main.get_highest_matches', return_value=[f'cat/pkg:{prefix}:-1.0.0'])
    mocker.patch('livecheck.main.catpkg_catpkgsplit',
                 return_value=('cat/pkg', 'cat', 'pkg', '1.0.0'))
    mocker.patch('livecheck.main.get_src_uris',
                 return_value=('https://example.com/pkg-1.0.0.tar.gz',))
    mocker.patch('livecheck.main.get_egit_repo', return_value=('', ''))
    mocker.patch('livecheck.main.get_aux', new_callable=mocker.AsyncMock, return_value=[])
    mocker.patch('livecheck.main.parse_url', side_effect=fake_parse_url)
    mocker.patch('livecheck.main.log')

    results = await get_props(search_dir=fake_repo,
                              repo_root=fake_repo,
                              settings=mock_settings2,
                              names=['cat/pkg'],
                              exclude=[])

    assert seen_prefixes == [prefix]
    assert mock_settings2.restrict_version_process is None
    assert results == [('cat', 'pkg', '1.0.0', '1.1.0', '', '', '')]


@pytest.mark.asyncio
async def test_get_props_exclude_package(mocker: MockerFixture, fake_repo: Path,
                                         mock_settings2: Mock) -> None:
    mocker.patch('livecheck.main.get_highest_matches', return_value=['cat/pkg-1.0.0'])
    mocker.patch('livecheck.main.catpkg_catpkgsplit',
                 return_value=('cat/pkg', 'cat', 'pkg', '1.0.0'))
    mocker.patch('livecheck.main.get_src_uris',
                 return_value=('https://example.com/pkg-1.0.0.tar.gz',))
    mocker.patch('livecheck.main.get_egit_repo', return_value=('', ''))
    mocker.patch('livecheck.main.log')
    results = await get_props(search_dir=fake_repo,
                              repo_root=fake_repo,
                              settings=mock_settings2,
                              names=['cat/pkg'],
                              exclude=['cat/pkg'])
    assert results == []


@pytest.mark.asyncio
async def test_get_props_no_matches(mocker: MockerFixture, fake_repo: Path,
                                    mock_settings2: Mock) -> None:
    mocker.patch('livecheck.main.get_highest_matches', return_value=[])
    mocker.patch('livecheck.main.log')
    with pytest.raises(click.Abort):
        await get_props(search_dir=fake_repo,
                        repo_root=fake_repo,
                        settings=mock_settings2,
                        names=['cat/pkg'],
                        exclude=[])


@pytest.mark.asyncio
async def test_get_props_type_none_skips(mocker: MockerFixture, fake_repo: Path,
                                         mock_settings2: Mock) -> None:
    mock_settings2.type_packages = {'cat/pkg': mocker.Mock()}
    mock_settings2.type_packages['cat/pkg'] = 'none'
    mocker.patch('livecheck.main.get_highest_matches', return_value=['cat/pkg-1.0.0'])
    mocker.patch('livecheck.main.catpkg_catpkgsplit',
                 return_value=('cat/pkg', 'cat', 'pkg', '1.0.0'))
    mocker.patch('livecheck.main.get_src_uris',
                 return_value=('https://example.com/pkg-1.0.0.tar.gz',))
    mocker.patch('livecheck.main.get_egit_repo', return_value=('', ''))
    mocker.patch('livecheck.main.log')
    results = await get_props(search_dir=fake_repo,
                              repo_root=fake_repo,
                              settings=mock_settings2,
                              names=['cat/pkg'],
                              exclude=[])
    assert results == []


@pytest.mark.asyncio
@pytest.mark.parametrize('report_errors', [True, False])
async def test_get_props_reports_http_failures(mocker: MockerFixture, fake_repo: Path,
                                               mock_settings2: Mock, caplog: LogCaptureFixture, *,
                                               report_errors: bool) -> None:
    mock_settings2.type_packages = {'cat/pkg': 'none'}
    mocker.patch('livecheck.main.get_highest_matches', return_value=['cat/pkg-1.0.0'])
    mocker.patch('livecheck.main.catpkg_catpkgsplit',
                 return_value=('cat/pkg', 'cat', 'pkg', '1.0.0'))
    mocker.patch('livecheck.main.get_src_uris',
                 return_value=('https://example.com/pkg-1.0.0.tar.gz',))
    mocker.patch('livecheck.main.get_egit_repo', return_value=('', ''))
    mocker.patch('livecheck.main.get_request_failure_count', side_effect=[0, 1])
    failed: list[str] = []
    with caplog.at_level(logging.ERROR):
        results = await get_props(search_dir=fake_repo,
                                  repo_root=fake_repo,
                                  settings=mock_settings2,
                                  names=['cat/pkg'],
                                  exclude=[],
                                  on_error=failed.append if report_errors else None)
    assert results == []
    assert failed == (['cat/pkg-1.0.0'] if report_errors else [])
    assert any('after HTTP failures' in record.message for record in caplog.records)


@pytest.mark.asyncio
async def test_get_props_type_metadata_calls_parse_metadata(mocker: MockerFixture, fake_repo: Path,
                                                            mock_settings2: Mock) -> None:
    mock_settings2.type_packages = {'cat/pkg': 'metadata'}
    mocker.patch('livecheck.main.get_highest_matches', return_value=['cat/pkg-1.0.0'])
    mocker.patch('livecheck.main.catpkg_catpkgsplit',
                 return_value=('cat/pkg', 'cat', 'pkg', '1.0.0'))
    mocker.patch('livecheck.main.get_src_uris',
                 return_value=('https://example.com/pkg-1.0.0.tar.gz',))
    mocker.patch('livecheck.main.get_egit_repo', return_value=('', ''))
    mocker.patch('livecheck.main.parse_metadata', return_value=('ver', 'sha', 'date', 'url'))
    mocker.patch('livecheck.main.log')
    results = await get_props(search_dir=fake_repo,
                              repo_root=fake_repo,
                              settings=mock_settings2,
                              names=['cat/pkg'],
                              exclude=[])
    assert results == [('cat', 'pkg', '1.0.0', 'ver', 'sha', 'date', 'url')]


@pytest.mark.asyncio
async def test_get_props_no_names_argument_yields(mocker: MockerFixture, fake_repo: Path,
                                                  mock_settings2: Mock) -> None:
    # Setup: create two ebuild files in the repo
    ebuild1 = fake_repo / 'cat1' / 'pkg1' / 'pkg1-1.0.0.ebuild'
    ebuild2 = fake_repo / 'cat2' / 'pkg2' / 'pkg2-2.0.0.ebuild'
    ebuild1.parent.mkdir(parents=True, exist_ok=True)
    ebuild2.parent.mkdir(parents=True, exist_ok=True)
    ebuild1.write_text('EAPI=8\n', encoding='utf-8')
    ebuild2.write_text('EAPI=8\n', encoding='utf-8')
    mocker.patch('livecheck.main.get_repository_catpkgs', return_value=['cat1/pkg1', 'cat2/pkg2'])
    mock_get_highest_matches = mocker.patch('livecheck.main.get_highest_matches',
                                            return_value=['cat1/pkg1-1.0.0', 'cat2/pkg2-2.0.0'])

    def fake_catpkg_catpkgsplit(arg: str) -> tuple[str, str, str, str]:
        if arg == 'cat1/pkg1-1.0.0':
            return ('cat1/pkg1', 'cat1', 'pkg1', '1.0.0')
        if arg == 'cat2/pkg2-2.0.0':
            return ('cat2/pkg2', 'cat2', 'pkg2', '2.0.0')
        return ('cat/pkg', 'cat', 'pkg', '1.0.0')

    mocker.patch('livecheck.main.catpkg_catpkgsplit', side_effect=fake_catpkg_catpkgsplit)
    mocker.patch('livecheck.main.get_src_uris', return_value=('https://example.com/pkg.tar.gz',))
    mocker.patch('livecheck.main.get_egit_repo', return_value=('', ''))
    mocker.patch('livecheck.main.get_old_sha', return_value='')
    mocker.patch('livecheck.main.catpkgsplit2', return_value=('cat', 'pkg', '1.0.0', 'r0'))
    mocker.patch('livecheck.main.compare_versions', return_value=True)
    mocker.patch('livecheck.main.remove_leading_zeros', side_effect=lambda v: v)
    mocker.patch('livecheck.main.get_aux',
                 new_callable=mocker.AsyncMock,
                 return_value=['https://homepage'])
    mocker.patch('livecheck.main.log')
    per_ebuild = {
        'cat1/pkg1-1.0.0': ('ver1', 'sha1', 'date1', 'url1'),
        'cat2/pkg2-2.0.0': ('ver2', 'sha2', 'date2', 'url2')
    }

    def fake_parse_url(source: str, ebuild: str, *_: Any, **__: Any) -> tuple[str, str, str, str]:
        if source == 'https://homepage':
            return ('', '', '', '')
        return per_ebuild[ebuild]

    mocker.patch('livecheck.main.parse_url', side_effect=fake_parse_url)
    results = await get_props(search_dir=fake_repo,
                              repo_root=fake_repo,
                              settings=mock_settings2,
                              names=None,
                              exclude=[])
    assert results == [('cat1', 'pkg1', '1.0.0', 'ver1', 'sha1', 'date1', 'url1'),
                       ('cat2', 'pkg2', '2.0.0', 'ver2', 'sha2', 'date2', 'url2')]
    assert mock_get_highest_matches.call_args.args[0] == ['cat1/pkg1', 'cat2/pkg2']


@pytest.mark.asyncio
async def test_get_props_no_names_argument_exclude_all(mocker: MockerFixture, fake_repo: Path,
                                                       mock_settings2: Mock) -> None:
    ebuild1 = fake_repo / 'cat1' / 'pkg1' / 'pkg1-1.0.0.ebuild'
    ebuild1.parent.mkdir(parents=True, exist_ok=True)
    ebuild1.write_text('EAPI=8\n', encoding='utf-8')
    mocker.patch('livecheck.main.get_repository_catpkgs', return_value=['cat1/pkg1'])
    mocker.patch('livecheck.main.get_highest_matches', return_value=['cat1/pkg1-1.0.0'])
    mocker.patch('livecheck.main.catpkg_catpkgsplit',
                 return_value=('cat1/pkg1', 'cat1', 'pkg1', '1.0.0'))
    mocker.patch('livecheck.main.get_src_uris', return_value=('https://example.com/pkg.tar.gz',))
    mocker.patch('livecheck.main.get_egit_repo', return_value=('', ''))
    mocker.patch('livecheck.main.log')
    results = await get_props(search_dir=fake_repo,
                              repo_root=fake_repo,
                              settings=mock_settings2,
                              names=None,
                              exclude=['cat1/pkg1'])
    assert results == []


@pytest.mark.asyncio
async def test_get_props_no_names_argument_no_matches(mocker: MockerFixture, fake_repo: Path,
                                                      mock_settings2: Mock) -> None:
    mocker.patch('livecheck.main.get_repository_catpkgs', return_value=[])
    mocker.patch('livecheck.main.get_highest_matches', return_value=[])
    mocker.patch('livecheck.main.log')
    with pytest.raises(click.Abort):
        await get_props(search_dir=fake_repo,
                        repo_root=fake_repo,
                        settings=mock_settings2,
                        names=None,
                        exclude=[])


@pytest.mark.asyncio
async def test_get_props_type_davinci_calls_get_latest_davinci_package(
        mocker: MockerFixture, fake_repo: Path, mock_settings2: Mock) -> None:
    mock_settings2.type_packages = {'cat/pkg': 'davinci'}
    mocker.patch('livecheck.main.get_highest_matches', return_value=['cat/pkg-1.0.0'])
    mocker.patch('livecheck.main.catpkg_catpkgsplit',
                 return_value=('cat/pkg', 'cat', 'pkg', '1.0.0'))
    mocker.patch('livecheck.main.get_src_uris',
                 return_value=('https://example.com/pkg-1.0.0.tar.gz',))
    mocker.patch('livecheck.main.get_egit_repo', return_value=('', ''))
    mocker.patch('livecheck.main.get_old_sha', return_value='')
    mocker.patch('livecheck.main.catpkgsplit2', return_value=('cat', 'pkg', '1.0.0', 'r0'))
    mocker.patch('livecheck.main.compare_versions', return_value=True)
    mocker.patch('livecheck.main.remove_leading_zeros', side_effect=lambda v: v)
    mocker.patch('livecheck.main.get_aux',
                 new_callable=mocker.AsyncMock,
                 return_value=['https://homepage'])
    mocker.patch('livecheck.main.log')
    mock_get_latest_davinci_package = mocker.patch('livecheck.main.get_latest_davinci_package',
                                                   return_value='davinci_ver')
    results = await get_props(search_dir=fake_repo,
                              repo_root=fake_repo,
                              settings=mock_settings2,
                              names=['cat/pkg'],
                              exclude=[])
    assert results == [('cat', 'pkg', '1.0.0', 'davinci_ver', '', '', '')]
    mock_get_latest_davinci_package.assert_called_once_with('pkg')


@pytest.mark.asyncio
async def test_get_props_type_directory_calls_get_latest_directory_package(
        mocker: MockerFixture, fake_repo: Path, mock_settings2: Mock) -> None:
    mock_settings2.type_packages = {'cat/pkg': 'directory'}
    mock_settings2.custom_livechecks = {'cat/pkg': ('https://dir.example.com', None)}
    mocker.patch('livecheck.main.get_highest_matches', return_value=['cat/pkg-1.0.0'])
    mocker.patch('livecheck.main.catpkg_catpkgsplit',
                 return_value=('cat/pkg', 'cat', 'pkg', '1.0.0'))
    mocker.patch('livecheck.main.get_src_uris',
                 return_value=('https://example.com/pkg-1.0.0.tar.gz',))
    mocker.patch('livecheck.main.get_egit_repo', return_value=('', ''))
    mocker.patch('livecheck.main.get_old_sha', return_value='')
    mocker.patch('livecheck.main.catpkgsplit2', return_value=('cat', 'pkg', '1.0.0', 'r0'))
    mocker.patch('livecheck.main.compare_versions', return_value=True)
    mocker.patch('livecheck.main.remove_leading_zeros', side_effect=lambda v: v)
    mocker.patch('livecheck.main.get_aux',
                 new_callable=mocker.AsyncMock,
                 return_value=['https://homepage'])
    mocker.patch('livecheck.main.log')
    mock_get_latest_directory_package = mocker.patch('livecheck.main.get_latest_directory_package',
                                                     return_value=('dir_ver', 'dir_url'))
    results = await get_props(search_dir=fake_repo,
                              repo_root=fake_repo,
                              settings=mock_settings2,
                              names=['cat/pkg'],
                              exclude=[])
    assert results == [('cat', 'pkg', '1.0.0', 'dir_ver', '', '', 'dir_url')]
    mock_get_latest_directory_package.assert_called_once_with('https://dir.example.com',
                                                              'cat/pkg-1.0.0', mock_settings2)


@pytest.mark.asyncio
async def test_get_props_type_changelog_calls_get_latest_changelog_package(
        mocker: MockerFixture, fake_repo: Path, mock_settings2: Mock) -> None:
    mock_settings2.type_packages = {'cat/pkg': 'changelog'}
    mock_settings2.custom_livechecks = {'cat/pkg': ('https://example.com/CHANGELOG.md', '')}
    mocker.patch('livecheck.main.get_highest_matches', return_value=['cat/pkg-1.0.0'])
    mocker.patch('livecheck.main.catpkg_catpkgsplit',
                 return_value=('cat/pkg', 'cat', 'pkg', '1.0.0'))
    mocker.patch('livecheck.main.get_src_uris',
                 return_value=('https://example.com/pkg-1.0.0.tar.gz',))
    mocker.patch('livecheck.main.get_egit_repo', return_value=('', ''))
    mocker.patch('livecheck.main.get_old_sha', return_value='')
    mocker.patch('livecheck.main.catpkgsplit2', return_value=('cat', 'pkg', '1.0.0', 'r0'))
    mocker.patch('livecheck.main.compare_versions', return_value=True)
    mocker.patch('livecheck.main.remove_leading_zeros', side_effect=lambda v: v)
    mocker.patch('livecheck.main.get_aux',
                 new_callable=mocker.AsyncMock,
                 return_value=['https://homepage'])
    mocker.patch('livecheck.main.log')
    mock_get_latest_changelog_package = mocker.patch('livecheck.main.get_latest_changelog_package',
                                                     return_value='changelog_ver')
    results = await get_props(search_dir=fake_repo,
                              repo_root=fake_repo,
                              settings=mock_settings2,
                              names=['cat/pkg'],
                              exclude=[])
    assert results == [('cat', 'pkg', '1.0.0', 'changelog_ver', '', '', '')]
    mock_get_latest_changelog_package.assert_called_once_with(
        'cat/pkg-1.0.0', 'https://example.com/CHANGELOG.md', mock_settings2)


@pytest.mark.asyncio
async def test_get_props_type_repology_calls_get_latest_repology(mocker: MockerFixture,
                                                                 fake_repo: Path,
                                                                 mock_settings2: Mock) -> None:
    mock_settings2.type_packages = {'cat/pkg': 'repology'}
    mock_settings2.custom_livechecks = {'cat/pkg': ('repology_pkg', None)}
    mocker.patch('livecheck.main.get_highest_matches', return_value=['cat/pkg-1.0.0'])
    mocker.patch('livecheck.main.catpkg_catpkgsplit',
                 return_value=('cat/pkg', 'cat', 'pkg', '1.0.0'))
    mocker.patch('livecheck.main.get_src_uris',
                 return_value=('https://example.com/pkg-1.0.0.tar.gz',))
    mocker.patch('livecheck.main.get_egit_repo', return_value=('', ''))
    mocker.patch('livecheck.main.get_old_sha', return_value='')
    mocker.patch('livecheck.main.catpkgsplit2', return_value=('cat', 'pkg', '1.0.0', 'r0'))
    mocker.patch('livecheck.main.compare_versions', return_value=True)
    mocker.patch('livecheck.main.remove_leading_zeros', side_effect=lambda v: v)
    mocker.patch('livecheck.main.get_aux',
                 new_callable=mocker.AsyncMock,
                 return_value=['https://homepage'])
    mocker.patch('livecheck.main.log')
    mock_get_latest_repology = mocker.patch('livecheck.main.get_latest_repology',
                                            return_value='repo_ver')
    results = await get_props(search_dir=fake_repo,
                              repo_root=fake_repo,
                              settings=mock_settings2,
                              names=['cat/pkg'],
                              exclude=[])
    assert results == [('cat', 'pkg', '1.0.0', 'repo_ver', '', '', '')]
    mock_get_latest_repology.assert_called_once_with('cat/pkg-1.0.0', mock_settings2,
                                                     'repology_pkg')


@pytest.mark.asyncio
async def test_get_props_type_regex_calls_get_latest_regex_package(mocker: MockerFixture,
                                                                   fake_repo: Path,
                                                                   mock_settings2: Mock) -> None:
    mock_settings2.type_packages = {'cat/pkg': 'regex'}
    mock_settings2.custom_livechecks = {'cat/pkg': ('https://regex.example.com', 'v([0-9.]+)')}
    mocker.patch('livecheck.main.get_highest_matches', return_value=['cat/pkg-1.0.0'])
    mocker.patch('livecheck.main.catpkg_catpkgsplit',
                 return_value=('cat/pkg', 'cat', 'pkg', '1.0.0'))
    mocker.patch('livecheck.main.get_src_uris',
                 return_value=('https://example.com/pkg-1.0.0.tar.gz',))
    mocker.patch('livecheck.main.get_egit_repo', return_value=('', ''))
    mocker.patch('livecheck.main.get_old_sha', return_value='')
    mocker.patch('livecheck.main.catpkgsplit2', return_value=('cat', 'pkg', '1.0.0', 'r0'))
    mocker.patch('livecheck.main.compare_versions', return_value=True)
    mocker.patch('livecheck.main.remove_leading_zeros', side_effect=lambda v: v)
    mocker.patch('livecheck.main.get_aux',
                 new_callable=mocker.AsyncMock,
                 return_value=['https://homepage'])
    mocker.patch('livecheck.main.log')
    mock_get_latest_regex_package = mocker.patch(
        'livecheck.main.get_latest_regex_package',
        return_value=('regex_ver', 'regex_date', 'regex_url'))
    results = await get_props(search_dir=fake_repo,
                              repo_root=fake_repo,
                              settings=mock_settings2,
                              names=['cat/pkg'],
                              exclude=[])
    assert results == [('cat', 'pkg', '1.0.0', 'regex_ver', '', 'regex_date', 'regex_url')]
    mock_get_latest_regex_package.assert_called_once_with(
        'cat/pkg-1.0.0', 'https://regex.example.com', 'v([0-9.]+)', mock_settings2)


@pytest.mark.asyncio
async def test_get_props_type_checksum_calls_get_latest_checksum_package(
        mocker: MockerFixture, fake_repo: Path, mock_settings2: Mock) -> None:
    mock_settings2.type_packages = {'cat/pkg': 'checksum'}
    mock_settings2.request_headers = {}
    mock_settings2.request_params = {}
    mocker.patch('livecheck.main.get_highest_matches', return_value=['cat/pkg-1.0.0'])
    mocker.patch('livecheck.main.catpkg_catpkgsplit',
                 return_value=('cat/pkg', 'cat', 'pkg', '1.0.0'))
    mocker.patch('livecheck.main.get_src_uris',
                 return_value=('https://example.com/pkg-1.0.0.tar.gz',))
    mocker.patch('livecheck.main.get_egit_repo', return_value=('', ''))
    mocker.patch('livecheck.main.get_old_sha', return_value='')
    mocker.patch('livecheck.main.catpkgsplit2', return_value=('cat', 'pkg', '1.0.0', 'r0'))
    mocker.patch('livecheck.main.compare_versions', return_value=True)
    mocker.patch('livecheck.main.remove_leading_zeros', side_effect=lambda v: v)
    mocker.patch('livecheck.main.get_aux',
                 new_callable=mocker.AsyncMock,
                 return_value=['https://homepage'])
    mocker.patch('livecheck.main.log')
    mock_get_latest_checksum_package = mocker.patch('livecheck.main.get_latest_checksum_package',
                                                    return_value=('cs_ver', 'cs_date', 'cs_url'))
    results = await get_props(search_dir=fake_repo,
                              repo_root=fake_repo,
                              settings=mock_settings2,
                              names=['cat/pkg'],
                              exclude=[])
    assert results == [('cat', 'pkg', '1.0.0', 'cs_ver', '', 'cs_date', 'cs_url')]
    mock_get_latest_checksum_package.assert_called_once_with('https://example.com/pkg-1.0.0.tar.gz',
                                                             'cat/pkg-1.0.0',
                                                             str(fake_repo),
                                                             headers={},
                                                             params={})


@pytest.mark.asyncio
async def test_get_props_type_checksum_uses_custom_url(mocker: MockerFixture, fake_repo: Path,
                                                       mock_settings2: Mock) -> None:
    mock_settings2.type_packages = {'cat/pkg': 'checksum'}
    mock_settings2.custom_livechecks = {'cat/pkg': ('https://custom.example.com/file.tar.gz', '')}
    mock_settings2.request_headers = {'cat/pkg': {'Referer': 'https://example.com'}}
    mock_settings2.request_params = {'cat/pkg': {'key': 'value'}}
    mocker.patch('livecheck.main.get_highest_matches', return_value=['cat/pkg-1.0.0'])
    mocker.patch('livecheck.main.catpkg_catpkgsplit',
                 return_value=('cat/pkg', 'cat', 'pkg', '1.0.0'))
    mocker.patch('livecheck.main.get_src_uris',
                 return_value=('https://example.com/pkg-1.0.0.tar.gz',))
    mocker.patch('livecheck.main.get_egit_repo', return_value=('', ''))
    mocker.patch('livecheck.main.get_old_sha', return_value='')
    mocker.patch('livecheck.main.catpkgsplit2', return_value=('cat', 'pkg', '1.0.0', 'r0'))
    mocker.patch('livecheck.main.compare_versions', return_value=True)
    mocker.patch('livecheck.main.remove_leading_zeros', side_effect=lambda v: v)
    mocker.patch('livecheck.main.get_aux',
                 new_callable=mocker.AsyncMock,
                 return_value=['https://homepage'])
    mocker.patch('livecheck.main.log')
    mock_get_latest_checksum_package = mocker.patch('livecheck.main.get_latest_checksum_package',
                                                    return_value=('cs_ver', 'cs_date', 'cs_url'))
    results = await get_props(exclude=[],
                              names=['cat/pkg'],
                              repo_root=fake_repo,
                              search_dir=fake_repo,
                              settings=mock_settings2)
    assert results == [('cat', 'pkg', '1.0.0', 'cs_ver', '', 'cs_date', 'cs_url')]
    mock_get_latest_checksum_package.assert_called_once_with(
        'https://custom.example.com/file.tar.gz',
        'cat/pkg-1.0.0',
        str(fake_repo),
        headers={'Referer': 'https://example.com'},
        params={'key': 'value'})


@pytest.mark.parametrize(('old_sha', 'expected_url'),
                         [('', 'egit_url'), ('abc123def456', 'egit_url/commit/abc123def456')],
                         ids=['no-sha', 'sha'])
@pytest.mark.asyncio
async def test_get_props_type_commit_calls_parse_url(mocker: MockerFixture, fake_repo: Path,
                                                     mock_settings2: Mock, old_sha: str,
                                                     expected_url: str) -> None:
    mock_settings2.type_packages = {'cat/pkg': 'commit'}
    mocker.patch('livecheck.main.get_highest_matches', return_value=['cat/pkg-1.0.0'])
    mocker.patch('livecheck.main.catpkg_catpkgsplit',
                 return_value=('cat/pkg', 'cat', 'pkg', '1.0.0'))
    mocker.patch('livecheck.main.get_src_uris',
                 return_value=('https://example.com/pkg-1.0.0.tar.gz',))
    mocker.patch('livecheck.main.get_egit_repo', return_value=('egit_url', ''))
    mocker.patch('livecheck.main.get_old_sha', return_value=old_sha)
    mocker.patch('livecheck.main.catpkgsplit2', return_value=('cat', 'pkg', '1.0.0', 'r0'))
    mocker.patch('livecheck.main.compare_versions', return_value=True)
    mocker.patch('livecheck.main.remove_leading_zeros', side_effect=lambda v: v)
    mocker.patch('livecheck.main.get_aux',
                 new_callable=mocker.AsyncMock,
                 return_value=['https://homepage'])
    mocker.patch('livecheck.main.log')
    mock_parse_url = mocker.patch(
        'livecheck.main.parse_url',
        return_value=('commit_ver', 'commit_sha', 'commit_date', 'commit_url'))
    results = await get_props(search_dir=fake_repo,
                              repo_root=fake_repo,
                              settings=mock_settings2,
                              names=['cat/pkg'],
                              exclude=[])
    assert results == [('cat', 'pkg', '1.0.0', 'commit_ver', 'commit_sha', 'commit_date',
                        'commit_url')]
    mock_parse_url.assert_called_once_with(expected_url,
                                           'cat/pkg-1.0.0',
                                           mock_settings2,
                                           force_sha=True)


@pytest.mark.asyncio
async def test_get_props_with_egit_repo_and_branch(mocker: MockerFixture, fake_repo: Path,
                                                   mock_settings2: Mock) -> None:
    # Setup mocks for get_highest_matches and catpkg_catpkgsplit
    mocker.patch('livecheck.main.get_highest_matches', return_value=['cat/pkg-1.0.0'])
    mocker.patch('livecheck.main.catpkg_catpkgsplit',
                 return_value=('cat/pkg', 'cat', 'pkg', '1.0.0'))
    mocker.patch('livecheck.main.get_src_uris',
                 return_value=('https://example.com/pkg-1.0.0.tar.gz',))
    # get_egit_repo returns egit url and branch
    egit_url = 'https://github.com/org/repo.git'
    branch_name = 'main'
    mock_get_egit_repo = mocker.patch('livecheck.main.get_egit_repo',
                                      return_value=(egit_url, branch_name))
    mocker.patch('livecheck.main.get_old_sha', return_value='abcdef1')
    mocker.patch('livecheck.main.catpkgsplit2', return_value=('cat', 'pkg', '1.0.0', 'r0'))
    mocker.patch('livecheck.main.compare_versions', return_value=True)
    mocker.patch('livecheck.main.remove_leading_zeros', side_effect=lambda v: v)
    mocker.patch('livecheck.main.get_aux',
                 new_callable=mocker.AsyncMock,
                 return_value=['https://homepage'])
    mock_log = mocker.patch('livecheck.main.log')
    # parse_url returns a version, sha, date, url
    mock_parse_url = mocker.patch(
        'livecheck.main.parse_url',
        return_value=('ver', 'sha', 'date', 'https://github.com/org/repo.git/commit/abcdef1'))
    # settings.type_packages is empty so default path is taken
    results = await get_props(search_dir=fake_repo,
                              repo_root=fake_repo,
                              settings=mock_settings2,
                              names=['cat/pkg'],
                              exclude=[])
    assert results == [('cat', 'pkg', '1.0.0', 'ver', 'sha', 'date',
                        'https://github.com/org/repo.git/commit/abcdef1')]
    # Ensure get_egit_repo was called and branch was set in settings
    mock_get_egit_repo.assert_called_once()
    assert mock_settings2.branches['cat/pkg'] == branch_name
    mock_parse_url.assert_called_once_with(egit_url + '/commit/' + 'abcdef1',
                                           'cat/pkg-1.0.0',
                                           mock_settings2,
                                           force_sha=True)
    mock_log.info.assert_any_call('Processing: %s | Version: %s', 'cat/pkg', '1.0.0')


@pytest.mark.asyncio
async def test_get_props_sync_version_yields(mocker: MockerFixture, fake_repo: Path,
                                             mock_settings2: Mock) -> None:
    # Setup: catpkg is in settings.sync_version
    mock_settings2.sync_version = {'cat/pkg': 'cat/pkg-2.0.0'}
    mocker.patch(
        'livecheck.main.get_highest_matches',
        side_effect=[
            ['cat/pkg-1.0.0'],  # for main get_highest_matches
            ['cat/pkg-2.0.0']  # for sync_version get_highest_matches
        ])
    mocker.patch('livecheck.main.catpkg_catpkgsplit',
                 side_effect=[('cat/pkg', 'cat', 'pkg', '1.0.0'),
                              ('cat/pkg', 'cat', 'pkg', '2.0.0')])
    mocker.patch('livecheck.main.get_src_uris',
                 return_value=('https://example.com/pkg-1.0.0.tar.gz',))
    mocker.patch('livecheck.main.get_egit_repo', return_value=('', ''))
    mocker.patch('livecheck.main.get_old_sha', return_value='')
    mocker.patch('livecheck.main.catpkgsplit2', return_value=('cat', 'pkg', '1.0.0', 'r0'))
    mocker.patch('livecheck.main.compare_versions', return_value=True)
    mocker.patch('livecheck.main.remove_leading_zeros', side_effect=lambda v: v)
    mocker.patch('livecheck.main.get_aux',
                 new_callable=mocker.AsyncMock,
                 return_value=['https://homepage'])
    mocker.patch('livecheck.main.log')
    mocker.patch('livecheck.main.parse_url', return_value=('', '', '', ''))
    results = await get_props(search_dir=fake_repo,
                              repo_root=fake_repo,
                              settings=mock_settings2,
                              names=['cat/pkg'],
                              exclude=[])
    # Should yield with last_version from sync_version (with -r* removed)
    assert results == [('cat', 'pkg', '1.0.0', '2.0.0', '', '', '')]


@pytest.mark.asyncio
async def test_get_props_sync_version_no_matches(mocker: MockerFixture, fake_repo: Path,
                                                 mock_settings2: Mock) -> None:
    mock_settings2.sync_version = {'cat/pkg': 'cat/pkg-2.0.0'}
    mocker.patch(
        'livecheck.main.get_highest_matches',
        side_effect=[
            ['cat/pkg-1.0.0'],  # for main get_highest_matches
            []  # for sync_version get_highest_matches
        ])
    mocker.patch('livecheck.main.catpkg_catpkgsplit',
                 return_value=('cat/pkg', 'cat', 'pkg', '1.0.0'))
    mocker.patch('livecheck.main.get_src_uris',
                 return_value=('https://example.com/pkg-1.0.0.tar.gz',))
    mocker.patch('livecheck.main.get_egit_repo', return_value=('', ''))
    mocker.patch('livecheck.main.get_old_sha', return_value='')
    mocker.patch('livecheck.main.catpkgsplit2', return_value=('cat', 'pkg', '1.0.0', 'r0'))
    mocker.patch('livecheck.main.compare_versions', return_value=True)
    mocker.patch('livecheck.main.remove_leading_zeros', side_effect=lambda v: v)
    mocker.patch('livecheck.main.get_aux',
                 new_callable=mocker.AsyncMock,
                 return_value=['https://homepage'])
    mocker.patch('livecheck.main.log')
    mocker.patch('livecheck.main.parse_url', return_value=('', '', '', ''))
    results = await get_props(search_dir=fake_repo,
                              repo_root=fake_repo,
                              settings=mock_settings2,
                              names=['cat/pkg'],
                              exclude=[])
    assert results == []


@pytest.mark.asyncio
async def test_get_props_no_last_version_no_top_hash_uses_homepage(mocker: MockerFixture,
                                                                   fake_repo: Path,
                                                                   mock_settings2: Mock) -> None:
    mocker.patch('livecheck.main.get_highest_matches', return_value=['cat/pkg-1.0.0'])
    mocker.patch('livecheck.main.catpkg_catpkgsplit',
                 return_value=('cat/pkg', 'cat', 'pkg', '1.0.0'))
    mocker.patch('livecheck.main.get_src_uris',
                 return_value=('https://example.com/pkg-1.0.0.tar.gz',))
    mocker.patch('livecheck.main.get_egit_repo', return_value=('', ''))
    mocker.patch('livecheck.main.get_old_sha', return_value='')
    mocker.patch('livecheck.main.catpkgsplit2', return_value=('cat', 'pkg', '1.0.0', 'r0'))
    mocker.patch('livecheck.main.compare_versions', return_value=True)
    mocker.patch('livecheck.main.remove_leading_zeros', side_effect=lambda v: v)
    mocker.patch('livecheck.main.get_aux',
                 new_callable=mocker.AsyncMock,
                 return_value=['https://homepage1', 'https://homepage2'])
    mocker.patch('livecheck.main.log')
    parse_url_mock = mocker.patch(
        'livecheck.main.parse_url',
        side_effect=[
            ('', '', '', ''),  # for src_uri
            ('ver', 'sha', 'date', 'url')  # for homepage1
        ])
    results = await get_props(search_dir=fake_repo,
                              repo_root=fake_repo,
                              settings=mock_settings2,
                              names=['cat/pkg'],
                              exclude=[])
    assert results == [('cat', 'pkg', '1.0.0', 'ver', 'sha', 'date', 'url')]
    assert parse_url_mock.call_count == 2
    parse_url_mock.assert_any_call('https://example.com/pkg-1.0.0.tar.gz',
                                   'cat/pkg-1.0.0',
                                   mock_settings2,
                                   force_sha=False)
    parse_url_mock.assert_any_call('https://homepage1',
                                   'cat/pkg-1.0.0',
                                   mock_settings2,
                                   force_sha=False)


def _patch_get_props_common(mocker: MockerFixture, src_uris: tuple[str, ...],
                            homes: list[str]) -> None:
    mocker.patch('livecheck.main.get_highest_matches', return_value=['cat/pkg-1.0.0'])
    mocker.patch('livecheck.main.catpkg_catpkgsplit',
                 return_value=('cat/pkg', 'cat', 'pkg', '1.0.0'))
    mocker.patch('livecheck.main.get_src_uris', return_value=src_uris)
    mocker.patch('livecheck.main.get_old_sha', return_value='')
    mocker.patch('livecheck.main.get_aux', new_callable=mocker.AsyncMock, return_value=homes)
    mocker.patch('livecheck.main.log')


@pytest.mark.asyncio
async def test_get_props_selects_newest_version_across_src_uris(mocker: MockerFixture,
                                                                fake_repo: Path,
                                                                mock_settings2: Mock) -> None:
    _patch_get_props_common(
        mocker, ('https://a.example.com/pkg-1.0.0.tar.gz', 'https://b.example.com/pkg-1.0.0.tar.gz',
                 'https://c.example.com/pkg-1.0.0.tar.gz'), ['https://homepage'])
    mocker.patch('livecheck.main.get_egit_repo', return_value=('', ''))
    by_source = {
        'https://a.example.com/pkg-1.0.0.tar.gz': ('1.0.1', '', '', 'url-a'),
        'https://b.example.com/pkg-1.0.0.tar.gz': ('1.2.0', '', '', 'url-b'),
        'https://c.example.com/pkg-1.0.0.tar.gz': ('1.1.0', '', '', 'url-c')
    }
    parse_url_mock = mocker.patch('livecheck.main.parse_url',
                                  side_effect=lambda source, *_, **__: by_source[source])
    results = await get_props(search_dir=fake_repo,
                              repo_root=fake_repo,
                              settings=mock_settings2,
                              names=['cat/pkg'],
                              exclude=[])
    assert results == [('cat', 'pkg', '1.0.0', '1.2.0', '', '', 'url-b')]
    assert parse_url_mock.call_count == 3


@pytest.mark.asyncio
async def test_get_props_prefers_versioned_result_over_commit_only(mocker: MockerFixture,
                                                                   fake_repo: Path,
                                                                   mock_settings2: Mock) -> None:
    _patch_get_props_common(mocker, ('https://github.com/org/repo/archive/abc.tar.gz',
                                     'https://b.example.com/pkg-1.0.0.tar.gz'), [])
    mocker.patch('livecheck.main.get_egit_repo', return_value=('', ''))
    by_source = {
        'https://github.com/org/repo/archive/abc.tar.gz': ('', 'sha', 'date', 'url-a'),
        'https://b.example.com/pkg-1.0.0.tar.gz': ('1.1.0', '', '', 'url-b')
    }
    mocker.patch('livecheck.main.parse_url', side_effect=lambda source, *_, **__: by_source[source])
    results = await get_props(search_dir=fake_repo,
                              repo_root=fake_repo,
                              settings=mock_settings2,
                              names=['cat/pkg'],
                              exclude=[])
    assert results == [('cat', 'pkg', '1.0.0', '1.1.0', '', '', 'url-b')]


@pytest.mark.asyncio
async def test_get_props_commit_only_results_follow_source_order(mocker: MockerFixture,
                                                                 fake_repo: Path,
                                                                 mock_settings2: Mock) -> None:
    _patch_get_props_common(mocker, ('https://github.com/org/pkg/archive/1.0.0.tar.gz',
                                     'https://github.com/mirror/pkg/archive/1.0.0.tar.gz'), [])
    mocker.patch('livecheck.main.get_egit_repo', return_value=('', ''))
    by_source = {
        'https://github.com/org/pkg/archive/1.0.0.tar.gz': ('', 'sha-a', 'd1', 'url-a'),
        'https://github.com/mirror/pkg/archive/1.0.0.tar.gz': ('', 'sha-b', 'd2', 'url-b')
    }
    mocker.patch('livecheck.main.parse_url', side_effect=lambda source, *_, **__: by_source[source])
    results = await get_props(search_dir=fake_repo,
                              repo_root=fake_repo,
                              settings=mock_settings2,
                              names=['cat/pkg'],
                              exclude=[])
    assert results == [('cat', 'pkg', '1.0.0', '', 'sha-a', 'd1', 'url-a')]


@pytest.mark.asyncio
async def test_get_props_equal_versions_follow_source_order(mocker: MockerFixture, fake_repo: Path,
                                                            mock_settings2: Mock) -> None:
    _patch_get_props_common(
        mocker,
        ('https://a.example.com/pkg-1.0.0.tar.gz', 'https://b.example.com/pkg-1.0.0.tar.gz'), [])
    mocker.patch('livecheck.main.get_egit_repo', return_value=('', ''))
    by_source = {
        'https://a.example.com/pkg-1.0.0.tar.gz': ('1.2.0', '', '', 'url-a'),
        'https://b.example.com/pkg-1.0.0.tar.gz': ('1.2.0', '', '', 'url-b')
    }
    mocker.patch('livecheck.main.parse_url', side_effect=lambda source, *_, **__: by_source[source])
    results = await get_props(search_dir=fake_repo,
                              repo_root=fake_repo,
                              settings=mock_settings2,
                              names=['cat/pkg'],
                              exclude=[])
    assert results == [('cat', 'pkg', '1.0.0', '1.2.0', '', '', 'url-a')]


@pytest.mark.asyncio
@pytest.mark.parametrize('ebuild_version', ['1.0.0', '1.0.0-r2'])
async def test_get_props_skips_src_uris_of_other_projects(mocker: MockerFixture, fake_repo: Path,
                                                          mock_settings2: Mock,
                                                          ebuild_version: str) -> None:
    _patch_get_props_common(mocker, ('https://github.com/org/pkg/archive/abc123.tar.gz',
                                     'https://github.com/other/dep/archive/def456.tar.gz',
                                     'https://github.com/org/pkg/releases/download/v1.0.0/x.a'), [])
    mocker.patch('livecheck.main.catpkg_catpkgsplit',
                 return_value=('cat/pkg', 'cat', 'pkg', ebuild_version))
    mocker.patch('livecheck.main.get_highest_matches', return_value=[f'cat/pkg-{ebuild_version}'])
    mocker.patch('livecheck.main.get_egit_repo', return_value=('', ''))
    parse_url_mock = mocker.patch('livecheck.main.parse_url', return_value=('1.1.0', '', '', 'url'))
    results = await get_props(search_dir=fake_repo,
                              repo_root=fake_repo,
                              settings=mock_settings2,
                              names=['cat/pkg'],
                              exclude=[])
    assert results == [('cat', 'pkg', ebuild_version, '1.1.0', '', '', 'url')]
    assert [call.args[0] for call in parse_url_mock.call_args_list] == [
        'https://github.com/org/pkg/archive/abc123.tar.gz',
        'https://github.com/org/pkg/releases/download/v1.0.0/x.a'
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize(('pkg', 'src_uris', 'expected'), [
    ('vscode-vsce',
     ('https://registry.yarnpkg.com/@azure/abort-controller/-/abort-controller-1.1.0.tgz',
      'https://registry.yarnpkg.com/@vscode/vsce/-/vsce-3.2.1.tgz',
      'https://registry.yarnpkg.com/ansi-styles/-/ansi-styles-3.2.1.tgz',
      'https://registry.yarnpkg.com/cockatiel/-/cockatiel-3.2.1.tgz'),
     ('https://registry.yarnpkg.com/@azure/abort-controller/-/abort-controller-1.1.0.tgz',
      'https://registry.yarnpkg.com/@vscode/vsce/-/vsce-3.2.1.tgz')),
    ('anything-llm',
     ('https://registry.yarnpkg.com/@75lb/deep-merge/-/deep-merge-1.1.2.tgz',
      'https://registry.yarnpkg.com/@qdrant/js-client-rest/-/js-client-rest-3.2.1.tgz',
      'https://github.com/Mintplex-Labs/anything-llm/archive/refs/tags/v3.2.1.tar.gz'),
     ('https://registry.yarnpkg.com/@75lb/deep-merge/-/deep-merge-1.1.2.tgz',
      'https://github.com/Mintplex-Labs/anything-llm/archive/refs/tags/v3.2.1.tar.gz')),
    ('cloudflared-bin',
     ('https://github.com/cloudflare/cloudflared/releases/download/3.2.1/cloudflared-linux-amd64',
      'https://example.com/mirror/cloudflared-3.2.1-linux-amd64',
      'https://example.com/mirror/other-3.2.1-linux-amd64'),
     ('https://github.com/cloudflare/cloudflared/releases/download/3.2.1/cloudflared-linux-amd64',
      'https://example.com/mirror/cloudflared-3.2.1-linux-amd64')),
    ('node-gyp', ('https://registry.yarnpkg.com/@isaacs/cliui/-/cliui-8.0.2.tgz',
                  'https://registry.yarnpkg.com/node_gyp/-/node_gyp-3.2.1.tgz'),
     ('https://registry.yarnpkg.com/@isaacs/cliui/-/cliui-8.0.2.tgz',
      'https://registry.yarnpkg.com/node_gyp/-/node_gyp-3.2.1.tgz')),
])
async def test_get_props_src_uri_must_include_package_name(mocker: MockerFixture, fake_repo: Path,
                                                           mock_settings2: Mock, pkg: str,
                                                           src_uris: tuple[str, ...],
                                                           expected: tuple[str, ...]) -> None:
    _patch_get_props_common(mocker, src_uris, [])
    mocker.patch('livecheck.main.catpkg_catpkgsplit',
                 return_value=(f'cat/{pkg}', 'cat', pkg, '3.2.1-r1'))
    mocker.patch('livecheck.main.get_highest_matches', return_value=[f'cat/{pkg}-3.2.1-r1'])
    mocker.patch('livecheck.main.get_egit_repo', return_value=('', ''))
    parse_url_mock = mocker.patch('livecheck.main.parse_url', return_value=('3.3.0', '', '', 'url'))
    await get_props(search_dir=fake_repo,
                    repo_root=fake_repo,
                    settings=mock_settings2,
                    names=[f'cat/{pkg}'],
                    exclude=[])
    assert tuple(call.args[0] for call in parse_url_mock.call_args_list) == expected


@pytest.mark.asyncio
@pytest.mark.parametrize(('pkg', 'version', 'src_uris', 'expected'), [
    ('foo', '3.2.1',
     ('https://x/foo-3.2.1.tar.gz',
      'https://github.com/Tatsh/tatsh-overlay/releases/download/dist/foo-3.2.1-crates.tar.xz',
      'https://github.com/Tatsh/tatsh-overlay/releases/download/dist/foo-3.2.1-vendor.tar.xz',
      'https://github.com/Tatsh/tatsh-overlay/releases/download/dist/foo-3.2.1-node_modules.tar.xz',
      'https://github.com/Tatsh/tatsh-overlay/releases/download/dist/foo-3.2.1-nuget.tar.xz',
      'https://github.com/Tatsh/tatsh-overlay/releases/download/dist/foo-3.2.1-mvn.tar.xz',
      'https://x/foo-3.2.1.tar.gz.asc', 'https://x/foo-3.2.1.tar.gz.sig',
      'https://x/foo-3.2.1.tar.gz.sha256', 'https://y/foo-3.2.1.tar.gz'),
     ('https://x/foo-3.2.1.tar.gz', 'https://y/foo-3.2.1.tar.gz')),
    ('foo', '3.2.1',
     ('https://x/foo-3.2.1.tar.gz.sig',
      'https://github.com/Tatsh/tatsh-overlay/releases/download/dist/foo-3.2.1-vendor.tar.xz',
      'https://x/foo-3.2.1.tar.gz', 'https://y/foo-3.2.1.tar.gz'),
     ('https://x/foo-3.2.1.tar.gz', 'https://y/foo-3.2.1.tar.gz')),
    ('foo', '3.2.1',
     ('https://x/foo-3.2.1.tar.gz.sig',
      'https://github.com/Tatsh/tatsh-overlay/releases/download/dist/foo-3.2.1-vendor.tar.xz'),
     ('https://x/foo-3.2.1.tar.gz.sig',)),
    ('go', '0.6',
     ('https://x/go-0.6.tar.gz', 'https://github.com/google/go-cmp/archive/v0.6.0.tar.gz',
      'https://github.com/golang/go/archive/refs/tags/go0.6.tar.gz'),
     ('https://x/go-0.6.tar.gz', 'https://github.com/golang/go/archive/refs/tags/go0.6.tar.gz')),
    ('foo', '1.0', ('https://x/foo-1.0.tar.gz', 'https://x/foo-theme-1.0.5.tar.gz',
                    'https://x/foo-extras-2.5.tar.gz', 'https://mirror/foo/1.0/foo-1.0.zip'),
     ('https://x/foo-1.0.tar.gz', 'https://mirror/foo/1.0/foo-1.0.zip')),
    ('foo', '2', ('https://x/foo-2.tar.gz', 'https://x/foo-extras-2.5.tar.gz',
                  'https://x/foo-plugin-2.9.tar.gz', 'https://x/v2/foo.tar.gz'),
     ('https://x/foo-2.tar.gz', 'https://x/v2/foo.tar.gz')),
    ('inquirerpy', '0.3.4',
     ('https://github.com/kazhala/InquirerPy/archive/refs/tags/0.3.4.tar.gz',
      'https://github.com/o/assets/releases/download/v2026.06.27.0/inquirerpy-0.3.4-fix.patch.xz',
      'https://dev.gentoo.org/~dev/distfiles/inquirerpy-0.3.4-patches.tar.xz',
      'https://x/inquirerpy-0.3.4-fix.patch', 'https://x/inquirerpy-0.3.4-fix.diff',
      'https://x/inquirerpy-0.3.4-fix.patch.gz', 'https://x/inquirerpy-0.3.4-fix.diff.bz2',
      'https://x/inquirerpy-0.3.4-fix.patch.zst', 'https://x/inquirerpy-0.3.4-fix.diff.xz',
      'https://mirror/inquirerpy-0.3.4.tar.gz'),
     ('https://github.com/kazhala/InquirerPy/archive/refs/tags/0.3.4.tar.gz',
      'https://mirror/inquirerpy-0.3.4.tar.gz')),
])
async def test_get_props_src_uri_filter_uses_whole_tokens(mocker: MockerFixture, fake_repo: Path,
                                                          mock_settings2: Mock, pkg: str,
                                                          version: str, src_uris: tuple[str, ...],
                                                          expected: tuple[str, ...]) -> None:
    _patch_get_props_common(mocker, src_uris, [])
    mocker.patch('livecheck.main.catpkg_catpkgsplit',
                 return_value=(f'cat/{pkg}', 'cat', pkg, version))
    mocker.patch('livecheck.main.get_highest_matches', return_value=[f'cat/{pkg}-{version}'])
    mocker.patch('livecheck.main.get_egit_repo', return_value=('', ''))
    parse_url_mock = mocker.patch('livecheck.main.parse_url', return_value=('9.9', '', '', 'url'))
    await get_props(search_dir=fake_repo,
                    repo_root=fake_repo,
                    settings=mock_settings2,
                    names=[f'cat/{pkg}'],
                    exclude=[])
    assert tuple(call.args[0] for call in parse_url_mock.call_args_list) == expected


@pytest.mark.asyncio
async def test_get_props_skips_failing_src_uri_location(mocker: MockerFixture, fake_repo: Path,
                                                        mock_settings2: Mock,
                                                        caplog: LogCaptureFixture) -> None:
    _patch_get_props_common(
        mocker,
        ('https://a.example.com/pkg-1.0.0.tar.gz', 'https://b.example.com/pkg-1.0.0.tar.gz'), [])
    mocker.patch('livecheck.main.get_egit_repo', return_value=('', ''))
    mocker.patch('livecheck.main.log', logging.getLogger('livecheck.main'))

    def fake_parse_url(source: str, *_: Any, **__: Any) -> tuple[str, str, str, str]:
        if source.startswith('https://b.'):
            msg = 'commit'
            raise KeyError(msg)
        return ('1.5.0', '', '', 'url-a')

    mocker.patch('livecheck.main.parse_url', side_effect=fake_parse_url)
    with caplog.at_level(logging.WARNING):
        results = await get_props(search_dir=fake_repo,
                                  repo_root=fake_repo,
                                  settings=mock_settings2,
                                  names=['cat/pkg'],
                                  exclude=[])
    assert results == [('cat', 'pkg', '1.0.0', '1.5.0', '', '', 'url-a')]
    assert any('Skipping SRC_URI location https://b.example.com/pkg-1.0.0.tar.gz' in message
               for message in caplog.messages)


@pytest.mark.asyncio
async def test_get_props_propagates_cancelled_src_uri_lookup(mocker: MockerFixture, fake_repo: Path,
                                                             mock_settings2: Mock) -> None:
    _patch_get_props_common(
        mocker,
        ('https://a.example.com/pkg-1.0.0.tar.gz', 'https://b.example.com/pkg-1.0.0.tar.gz'), [])
    mocker.patch('livecheck.main.get_egit_repo', return_value=('', ''))

    def fake_parse_url(source: str, *_: Any, **__: Any) -> tuple[str, str, str, str]:
        if source.startswith('https://b.'):
            raise asyncio.CancelledError
        return ('1.5.0', '', '', 'url-a')

    mocker.patch('livecheck.main.parse_url', side_effect=fake_parse_url)
    with pytest.raises(asyncio.CancelledError):
        await get_props(search_dir=fake_repo,
                        repo_root=fake_repo,
                        settings=mock_settings2,
                        names=['cat/pkg'],
                        exclude=[])


@pytest.mark.asyncio
async def test_get_props_reports_failure_when_every_src_uri_location_fails(
        mocker: MockerFixture, fake_repo: Path, mock_settings2: Mock) -> None:
    _patch_get_props_common(
        mocker,
        ('https://a.example.com/pkg-1.0.0.tar.gz', 'https://b.example.com/pkg-1.0.0.tar.gz'), [])
    mocker.patch('livecheck.main.get_egit_repo', return_value=('', ''))
    mocker.patch('livecheck.main.parse_url', side_effect=KeyError('commit'))
    failures: list[str] = []
    results = await get_props(search_dir=fake_repo,
                              repo_root=fake_repo,
                              settings=mock_settings2,
                              names=['cat/pkg'],
                              exclude=[],
                              on_error=failures.append)
    assert results == []
    assert failures == ['cat/pkg-1.0.0']


@pytest.mark.asyncio
async def test_get_props_sync_version_still_queries_egit(mocker: MockerFixture, fake_repo: Path,
                                                         mock_settings2: Mock) -> None:
    mock_settings2.sync_version = {'cat/pkg': 'cat/pkg-2.0.0'}
    mocker.patch('livecheck.main.get_highest_matches',
                 side_effect=[['cat/pkg-1.0.0'], ['cat/pkg-2.0.0-r1']])
    mocker.patch('livecheck.main.catpkg_catpkgsplit',
                 side_effect=[('cat/pkg', 'cat', 'pkg', '1.0.0'),
                              ('cat/pkg', 'cat', 'pkg', '2.0.0-r1')])
    mocker.patch('livecheck.main.get_src_uris',
                 return_value=('https://example.com/pkg-1.0.0.tar.gz',))
    mocker.patch('livecheck.main.get_egit_repo', return_value=('https://github.com/org/pkg', ''))
    mocker.patch('livecheck.main.get_old_sha', return_value='abcdef1')
    mocker.patch('livecheck.main.get_aux', new_callable=mocker.AsyncMock, return_value=[])
    mocker.patch('livecheck.main.log')
    parse_url_mock = mocker.patch('livecheck.main.parse_url',
                                  return_value=('', 'sha-new', '20250101', 'url-egit'))
    results = await get_props(search_dir=fake_repo,
                              repo_root=fake_repo,
                              settings=mock_settings2,
                              names=['cat/pkg'],
                              exclude=[])
    assert results == [('cat', 'pkg', '1.0.0', '', 'sha-new', '20250101', 'url-egit')]
    parse_url_mock.assert_called_once_with('https://github.com/org/pkg/commit/abcdef1',
                                           'cat/pkg-1.0.0',
                                           mock_settings2,
                                           force_sha=True)


@pytest.mark.asyncio
async def test_get_props_matches_src_uri_by_numeric_version_prefix(mocker: MockerFixture,
                                                                   fake_repo: Path,
                                                                   mock_settings2: Mock) -> None:
    _patch_get_props_common(
        mocker,
        ('https://a.example.com/pkg-0.65b0.tar.gz', 'https://b.example.com/pkg-0.65b0.tar.gz'), [])
    mocker.patch('livecheck.main.catpkg_catpkgsplit',
                 return_value=('cat/pkg', 'cat', 'pkg', '0.65_beta0'))
    mocker.patch('livecheck.main.get_highest_matches', return_value=['cat/pkg-0.65_beta0'])
    mocker.patch('livecheck.main.get_egit_repo', return_value=('', ''))
    parse_url_mock = mocker.patch('livecheck.main.parse_url',
                                  return_value=('0.66_beta0', '', '', 'url'))
    await get_props(search_dir=fake_repo,
                    repo_root=fake_repo,
                    settings=mock_settings2,
                    names=['cat/pkg'],
                    exclude=[])
    assert parse_url_mock.call_count == 2


@pytest.mark.asyncio
async def test_get_props_homepage_not_queried_when_src_uri_found(mocker: MockerFixture,
                                                                 fake_repo: Path,
                                                                 mock_settings2: Mock) -> None:
    _patch_get_props_common(mocker, ('https://a.example.com/pkg-1.0.0.tar.gz',),
                            ['https://homepage'])
    mocker.patch('livecheck.main.get_egit_repo', return_value=('', ''))
    parse_url_mock = mocker.patch('livecheck.main.parse_url',
                                  return_value=('1.5.0', '', '', 'url-a'))
    parse_metadata_mock = mocker.patch('livecheck.main.parse_metadata',
                                       return_value=('2.0.0', '', '', 'url-meta'))
    results = await get_props(search_dir=fake_repo,
                              repo_root=fake_repo,
                              settings=mock_settings2,
                              names=['cat/pkg'],
                              exclude=[])
    assert results == [('cat', 'pkg', '1.0.0', '1.5.0', '', '', 'url-a')]
    parse_url_mock.assert_called_once()
    parse_metadata_mock.assert_not_called()


@pytest.mark.asyncio
async def test_get_props_directory_listing_tries_every_source(mocker: MockerFixture,
                                                              fake_repo: Path,
                                                              mock_settings2: Mock) -> None:
    _patch_get_props_common(
        mocker,
        ('https://a.example.com/pkg-1.0.0.tar.gz', 'https://b.example.com/pkg-1.0.0.tar.gz'),
        ['https://homepage'])
    mocker.patch('livecheck.main.get_egit_repo', return_value=('', ''))
    mocker.patch('livecheck.main.parse_url', return_value=('', '', '', ''))
    mocker.patch('livecheck.main.get_latest_repology', return_value='')
    listing_mock = mocker.patch('livecheck.main.get_latest_directory_package',
                                side_effect=[('', ''), ('1.3.0', 'url-b')])
    results = await get_props(search_dir=fake_repo,
                              repo_root=fake_repo,
                              settings=mock_settings2,
                              names=['cat/pkg'],
                              exclude=[])
    assert results == [('cat', 'pkg', '1.0.0', '1.3.0', '', '', 'url-b')]
    assert listing_mock.call_count == 2
    listing_mock.assert_any_call('https://b.example.com/pkg-1.0.0.tar.gz', 'cat/pkg-1.0.0',
                                 mock_settings2)


@pytest.mark.asyncio
async def test_get_props_no_last_version_no_top_hash_no_homepage(mocker: MockerFixture,
                                                                 fake_repo: Path,
                                                                 mock_settings2: Mock) -> None:
    mocker.patch('livecheck.main.get_highest_matches', return_value=['cat/pkg-1.0.0'])
    mocker.patch('livecheck.main.catpkg_catpkgsplit',
                 return_value=('cat/pkg', 'cat', 'pkg', '1.0.0'))
    mocker.patch('livecheck.main.get_src_uris',
                 return_value=('https://example.com/pkg-1.0.0.tar.gz',))
    mocker.patch('livecheck.main.get_latest_repology', return_value='')
    mocker.patch('livecheck.main.get_egit_repo', return_value=('', ''))
    mocker.patch('livecheck.main.get_old_sha', return_value='')
    mocker.patch('livecheck.main.catpkgsplit2', return_value=('cat', 'pkg', '1.0.0', 'r0'))
    mocker.patch('livecheck.main.compare_versions', return_value=True)
    mocker.patch('livecheck.main.remove_leading_zeros', side_effect=lambda v: v)
    mocker.patch('livecheck.main.get_aux', new_callable=mocker.AsyncMock, return_value=[])
    mocker.patch('livecheck.main.log')
    mock_get_content = mocker.patch('livecheck.special.directory.get_content')
    mock_get_content.return_value = mocker.MagicMock(text='')
    parse_url_mock = mocker.patch('livecheck.main.parse_url', return_value=('', '', '', ''))
    results = await get_props(search_dir=fake_repo,
                              repo_root=fake_repo,
                              settings=mock_settings2,
                              names=['cat/pkg'],
                              exclude=[])
    assert results == []
    parse_url_mock.assert_called_once_with('https://example.com/pkg-1.0.0.tar.gz',
                                           'cat/pkg-1.0.0',
                                           mock_settings2,
                                           force_sha=False)


@pytest.mark.asyncio
async def test_get_props_no_last_version_no_top_hash_uses_directory(mocker: MockerFixture,
                                                                    fake_repo: Path,
                                                                    mock_settings2: Mock) -> None:
    mocker.patch('livecheck.main.get_highest_matches', return_value=['cat/pkg-1.0.0'])
    mocker.patch('livecheck.main.catpkg_catpkgsplit',
                 return_value=('cat/pkg', 'cat', 'pkg', '1.0.0'))
    mocker.patch('livecheck.main.get_src_uris',
                 return_value=('https://example.com/pkg-1.0.0.tar.gz',))
    mocker.patch('livecheck.main.get_egit_repo', return_value=('', ''))
    mocker.patch('livecheck.main.get_old_sha', return_value='')
    mocker.patch('livecheck.main.get_latest_repology', return_value='')
    mocker.patch('livecheck.main.catpkgsplit2', return_value=('cat', 'pkg', '1.0.0', 'r0'))
    mocker.patch('livecheck.main.compare_versions', return_value=True)
    mocker.patch('livecheck.main.remove_leading_zeros', side_effect=lambda v: v)
    mocker.patch('livecheck.main.get_aux', new_callable=mocker.AsyncMock, return_value=[])
    mocker.patch('livecheck.main.log')
    mocker.patch('livecheck.main.parse_url', return_value=('', '', '', ''))
    get_latest_directory_package_mock = mocker.patch('livecheck.main.get_latest_directory_package',
                                                     return_value=('dir_ver', 'dir_url'))
    mock_settings2.custom_livechecks = {'cat/pkg': ('https://dir.example.com', None)}
    results = await get_props(search_dir=fake_repo,
                              repo_root=fake_repo,
                              settings=mock_settings2,
                              names=['cat/pkg'],
                              exclude=[])
    assert results == [('cat', 'pkg', '1.0.0', 'dir_ver', '', '', 'dir_url')]
    get_latest_directory_package_mock.assert_called_once_with(
        'https://example.com/pkg-1.0.0.tar.gz', 'cat/pkg-1.0.0', mock_settings2)


@pytest.mark.asyncio
async def test_get_props_no_last_version_no_top_hash_uses_directory_loop_homes(
        mocker: MockerFixture, fake_repo: Path, mock_settings2: Mock) -> None:
    mocker.patch('livecheck.main.get_highest_matches', return_value=['cat/pkg-1.0.0'])
    mocker.patch('livecheck.main.catpkg_catpkgsplit',
                 return_value=('cat/pkg', 'cat', 'pkg', '1.0.0'))
    mocker.patch('livecheck.main.get_latest_repology', return_value='')
    mocker.patch('livecheck.main.get_src_uris',
                 return_value=('https://example.com/pkg-1.0.0.tar.gz',))
    mocker.patch('livecheck.main.get_egit_repo', return_value=('', ''))
    mocker.patch('livecheck.main.get_old_sha', return_value='')
    mocker.patch('livecheck.main.catpkgsplit2', return_value=('cat', 'pkg', '1.0.0', 'r0'))
    mocker.patch('livecheck.main.compare_versions', return_value=True)
    mocker.patch('livecheck.main.remove_leading_zeros', side_effect=lambda v: v)
    mocker.patch('livecheck.main.get_aux',
                 new_callable=mocker.AsyncMock,
                 return_value=['https://homepage1', 'https://homepage2'])
    mocker.patch('livecheck.main.log')
    mocker.patch('livecheck.main.parse_url', return_value=('', '', '', ''))
    get_latest_directory_package_mock = mocker.patch('livecheck.main.get_latest_directory_package',
                                                     side_effect=[('', ''), ('', ''),
                                                                  ('dir_ver', 'dir_url')])
    mock_settings2.custom_livechecks = {'cat/pkg': ('https://dir.example.com', None)}
    results = await get_props(search_dir=fake_repo,
                              repo_root=fake_repo,
                              settings=mock_settings2,
                              names=['cat/pkg'],
                              exclude=[])
    assert results == [('cat', 'pkg', '1.0.0', 'dir_ver', '', '', 'dir_url')]
    get_latest_directory_package_mock.assert_any_call('https://homepage1', 'cat/pkg-1.0.0',
                                                      mock_settings2)


@pytest.mark.parametrize(
    ('ebuild_content', 'url', 'expected'),
    [
        # SHA in ebuild, url unused
        ('SHA="abcdef1234567890abcdef1234567890abcdef12"\n', '',
         'abcdef1234567890abcdef1234567890abcdef12'),
        # COMMIT in ebuild, url unused
        ('COMMIT="1234567890abcdef1234567890abcdef12345678"\n', '',
         '1234567890abcdef1234567890abcdef12345678'),
        # EGIT_COMMIT in ebuild, url unused
        ('EGIT_COMMIT="fedcba9876543210fedcba9876543210fedcba98"\n', '',
         'fedcba9876543210fedcba9876543210fedcba98'),
        # No SHA/COMMIT in ebuild, url with sha at end
        ('EAPI=8\n', 'https://example.com/abcdef1', 'abcdef1'),
        # No SHA/COMMIT in ebuild, url with sha at end (slash)
        ('EAPI=8\n', 'https://example.com/abcdef1234567890abcdef1234567890abcdef12',
         'abcdef1234567890abcdef1234567890abcdef12'),
        # No SHA/COMMIT in ebuild, url with no slash
        ('EAPI=8\n', 'abcdef1', 'abcdef1'),
        # No SHA/COMMIT in ebuild, url empty
        ('EAPI=8\n', '', '')
    ])
def test_get_old_sha(tmp_path: Path, ebuild_content: str, url: str, expected: str) -> None:
    ebuild_path = tmp_path / 'test.ebuild'
    ebuild_path.write_text(ebuild_content, encoding='utf-8')
    result = get_old_sha(ebuild_path, url)
    assert result == expected


def test_get_old_sha_multiple_lines(tmp_path: Path) -> None:
    content = ('EAPI=8\n'
               'SHA="1111111111111111111111111111111111111111"\n'
               'SHA="2222222222222222222222222222222222222222"\n')
    ebuild_path = tmp_path / 'test.ebuild'
    ebuild_path.write_text(content, encoding='utf-8')
    result = get_old_sha(ebuild_path, '')
    assert result == '1111111111111111111111111111111111111111'


@pytest.mark.parametrize(
    ('ebuild_content', 'expected_egit', 'expected_branch'),
    [
        # Only EGIT_REPO_URI present, double quotes
        ('EGIT_REPO_URI="https://github.com/org/repo.git"\n', 'https://github.com/org/repo.git', ''
         ),
        # Only EGIT_REPO_URI present, single quotes
        ("EGIT_REPO_URI='https://gitlab.com/org/repo.git'\n", 'https://gitlab.com/org/repo.git', ''
         ),
        # Only EGIT_BRANCH present, double quotes
        ('EGIT_BRANCH="main"\n', '', 'main'),
        # Only EGIT_BRANCH present, single quotes
        ("EGIT_BRANCH='develop'\n", '', 'develop'),
        # Both present, EGIT_REPO_URI first
        ('EGIT_REPO_URI="https://github.com/org/repo.git"\nEGIT_BRANCH="main"\n',
         'https://github.com/org/repo.git', 'main'),
        # Both present, EGIT_BRANCH first
        ('EGIT_BRANCH="dev"\nEGIT_REPO_URI="https://github.com/org/repo.git"\n',
         'https://github.com/org/repo.git', 'dev'),
        # Both present, single quotes
        ("EGIT_BRANCH='dev'\nEGIT_REPO_URI='https://github.com/org/repo.git'\n",
         'https://github.com/org/repo.git', 'dev'),
        # Neither present
        ('EAPI=8\n', '', ''),
        # Both present, but with extra spaces
        ('   EGIT_REPO_URI="https://github.com/org/repo.git"   \n   EGIT_BRANCH="main"   \n', '', ''
         )
    ])
def test_get_egit_repo(tmp_path: Path, ebuild_content: str, expected_egit: str,
                       expected_branch: str) -> None:
    ebuild_path = tmp_path / 'test.ebuild'
    ebuild_path.write_text(ebuild_content, encoding='utf-8')
    egit, branch = get_egit_repo(ebuild_path)
    assert egit == expected_egit
    assert branch == expected_branch


@pytest.mark.parametrize('variable', ['${PN}', '$PN'])
def test_get_egit_repo_expands_package_variables(tmp_path: Path, variable: str) -> None:
    ebuild = tmp_path / 'dev-python' / 'example' / 'example-2.3.2-r1.ebuild'
    ebuild.parent.mkdir(parents=True)
    ebuild.write_text(
        f'EGIT_REPO_URI="https://gitlab.com/dslackw/{variable}"\n'
        'EGIT_BRANCH="v${PV}"\n',
        encoding='utf-8')
    assert get_egit_repo(ebuild) == ('https://gitlab.com/dslackw/example', 'v2.3.2')


@pytest.mark.parametrize(
    ('uri', 'branch', 'expected_uri', 'expected_branch'),
    [('https://example.com/repo$', 'release$', 'https://example.com/repo$', 'release$'),
     ('https://example.com/repo$5', 'release$5', 'https://example.com/repo$5', 'release$5'),
     ('https://example.com/${PN}', 'release$$', 'https://example.com/example', 'release$$'),
     ('https://example.com/repo$$', 'v${PV}', 'https://example.com/repo$$', 'v2.3.2'),
     ('https://example.com/${PN}$', 'v${PV}$', 'https://example.com/example$', 'v2.3.2$'),
     ('https://example.com/${PN}/$$USER', 'v${PV}', 'https://example.com/example/$USER', 'v2.3.2'),
     ('https://example.com/${PN}/$${literal}', 'v${PV}', 'https://example.com/example/${literal}',
      'v2.3.2'), ('https://example.com/${UNKNOWN}', 'release$', '', 'release$'),
     ('https://example.com/repo$', '${UNKNOWN}', 'https://example.com/repo$', '')])
def test_get_egit_repo_distinguishes_literal_dollars(tmp_path: Path, uri: str, branch: str,
                                                     expected_uri: str,
                                                     expected_branch: str) -> None:
    ebuild = tmp_path / 'example-2.3.2.ebuild'
    ebuild.write_text(f'EGIT_REPO_URI="{uri}"\nEGIT_BRANCH="{branch}"\n', encoding='utf-8')
    assert get_egit_repo(ebuild) == (expected_uri, expected_branch)


@pytest.mark.parametrize(('branch', 'expected_branch'), [('$(ver_cut 1-2)', '2.3'),
                                                         ('v$(ver_cut 1)', 'v2'),
                                                         ('$(ver_cut 2-)', '3.2'),
                                                         ('release-$(ver_cut 1-2)', 'release-2.3'),
                                                         ('$(ver_cut 4)', '')])
def test_get_egit_repo_resolves_ver_cut(tmp_path: Path, branch: str, expected_branch: str) -> None:
    ebuild = tmp_path / 'dev-php' / 'example' / 'example-2.3.2-r1.ebuild'
    ebuild.parent.mkdir(parents=True)
    ebuild.write_text(f'EGIT_REPO_URI="https://github.com/org/${{PN}}"\nEGIT_BRANCH="{branch}"\n',
                      encoding='utf-8')
    assert get_egit_repo(ebuild) == ('https://github.com/org/example', expected_branch)


@pytest.mark.parametrize('expression', [
    '${PN/pecl-/pecl_}', '${PV:0:3}', '${UNKNOWN:-$PN}', '${PN', '${PN}/${PV%%.*}',
    '$(ver_cut 1-2 ${PV})'
])
@pytest.mark.parametrize('field', ['EGIT_REPO_URI', 'EGIT_BRANCH'])
def test_get_egit_repo_skips_unsupported_expansions(tmp_path: Path, caplog: LogCaptureFixture,
                                                    expression: str, field: str) -> None:
    ebuild = tmp_path / 'example-2.3.2.ebuild'
    uri = f'https://example.com/{expression}' if field == 'EGIT_REPO_URI' else 'https://example.com/${PN}'
    branch = expression if field == 'EGIT_BRANCH' else 'v${PV}'
    ebuild.write_text(f'EGIT_REPO_URI="{uri}"\nEGIT_BRANCH="{branch}"\n', encoding='utf-8')
    expected = ('', 'v2.3.2') if field == 'EGIT_REPO_URI' else ('https://example.com/example', '')
    assert get_egit_repo(ebuild) == expected
    assert field in caplog.text
    assert 'unsupported expansion' in caplog.text


def test_get_egit_repo_skips_unresolved_variables(tmp_path: Path) -> None:
    ebuild = tmp_path / 'example-2.3.2.ebuild'
    ebuild.write_text('EGIT_REPO_URI="https://gitlab.com/${UNKNOWN}/example"\n', encoding='utf-8')
    assert get_egit_repo(ebuild) == ('', '')


def test_get_egit_repo_handles_empty_file(tmp_path: Path) -> None:
    ebuild_path = tmp_path / 'empty.ebuild'
    ebuild_path.write_text('', encoding='utf-8')
    egit, branch = get_egit_repo(ebuild_path)
    assert not egit
    assert not branch


def test_get_egit_repo_ignores_unrelated_lines(tmp_path: Path) -> None:
    content = ('EAPI=8\n'
               'DESCRIPTION="Test"\n'
               'HOMEPAGE="https://example.com"\n')
    ebuild_path = tmp_path / 'test.ebuild'
    ebuild_path.write_text(content, encoding='utf-8')
    egit, branch = get_egit_repo(ebuild_path)
    assert not egit
    assert not branch


@pytest.mark.parametrize(('version', 'sha', 'expected'),
                         [('1.2.3', '', '1.2.3'), ('1.2.3', None, '1.2.3'),
                          ('1.2.3', 'abcdef1', '1.2.3 (abcdef1)'),
                          ('20240101', 'deadbeef', '20240101 (deadbeef)'),
                          ('', 'cafebabe', ' (cafebabe)'), ('', '', ''),
                          ('v2.0.0', '1234567', 'v2.0.0 (1234567)')])
def test_str_version(version: str, sha: str, expected: str) -> None:
    assert str_version(version, sha) == expected


@pytest.fixture
def hook_dir(tmp_path: Path) -> Path:
    pre_dir = tmp_path / 'pre'
    post_dir = tmp_path / 'post'
    pre_dir.mkdir()
    post_dir.mkdir()
    pre_hook = pre_dir / 'hook1.sh'
    pre_hook.write_text('#!/bin/sh\necho pre', encoding='utf-8')
    pre_hook.chmod(0o755)
    post_hook = post_dir / 'hook2.sh'
    post_hook.write_text('#!/bin/sh\necho post', encoding='utf-8')
    post_hook.chmod(0o755)
    return tmp_path


@pytest.mark.asyncio
async def test_execute_hooks_runs_executable_files(mocker: MockerFixture, hook_dir: Path,
                                                   tmp_path: Path,
                                                   caplog: LogCaptureFixture) -> None:
    action = 'pre'
    cp = 'cat/pkg'
    search_dir = tmp_path
    str_old_version = '1.0.0'
    str_new_version = '1.0.1'
    old_sha = 'abc'
    new_sha = 'def'
    hash_date = '20240101'
    hook_path = hook_dir / action
    mocker.patch('os.access', return_value=True)
    mock_async_proc = mocker.AsyncMock()
    mock_async_proc.wait = mocker.AsyncMock(return_value=0)
    mock_create = mocker.patch('livecheck.main.asyncio.create_subprocess_exec',
                               return_value=mock_async_proc)
    with caplog.at_level(logging.DEBUG):
        await execute_hooks(hook_dir, action, search_dir, cp, str_old_version, str_new_version,
                            old_sha, new_sha, hash_date)
    mock_create.assert_called_once()
    args = mock_create.call_args[0]
    assert str(hook_path / 'hook1.sh') == args[0]
    assert f'Running hook `{hook_path / "hook1.sh"}`.' in caplog.messages


@pytest.mark.asyncio
async def test_execute_hooks_skips_non_executable_files(mocker: MockerFixture,
                                                        tmp_path: Path) -> None:
    action = 'pre'
    hook_path = tmp_path / action
    hook_path.mkdir()
    non_exec_file = hook_path / 'not_exec.sh'
    non_exec_file.write_text('#!/bin/sh\necho test', encoding='utf-8')
    non_exec_file.chmod(0o644)
    mocker.patch('os.access', return_value=False)
    mock_run = mocker.patch('livecheck.main.asyncio.create_subprocess_exec')
    mocker.patch('livecheck.main.log.debug')
    await execute_hooks(tmp_path, action, tmp_path, 'cp', 'old', 'new', 'sha1', 'sha2', 'date')
    mock_run.assert_not_called()


@pytest.mark.asyncio
async def test_execute_hooks_handles_invalid_hook_dir_arg(mocker: MockerFixture,
                                                          tmp_path: Path) -> None:
    mocker.patch('os.access', return_value=True)
    mock_run = mocker.patch('livecheck.main.asyncio.create_subprocess_exec')
    await execute_hooks(tmp_path, 'pre', tmp_path, 'cp', 'old', 'new', 'sha1', 'sha2', 'date')
    mock_run.assert_not_called()


@pytest.mark.asyncio
async def test_execute_hooks_handles_invalid_hook_dir_none(mocker: MockerFixture,
                                                           tmp_path: Path) -> None:
    mock_run = mocker.patch('livecheck.main.asyncio.create_subprocess_exec')
    await execute_hooks(None, 'pre', tmp_path, 'cp', 'old', 'new', 'sha1', 'sha2', 'date')
    mock_run.assert_not_called()


@pytest.mark.asyncio
async def test_execute_hooks_handles_nonzero_returncode(mocker: MockerFixture,
                                                        tmp_path: Path) -> None:
    action = 'pre'
    hook_path = tmp_path / action
    hook_path.mkdir()
    exec_file = hook_path / 'fail.sh'
    exec_file.write_text('#!/bin/sh\nexit 1', encoding='utf-8')
    exec_file.chmod(0o755)
    mocker.patch('os.access', return_value=True)
    mock_async_proc_fail = mocker.AsyncMock()
    mock_async_proc_fail.wait = mocker.AsyncMock(return_value=1)
    mock_run = mocker.patch('livecheck.main.asyncio.create_subprocess_exec',
                            return_value=mock_async_proc_fail)
    mocker.patch('livecheck.main.log.debug')
    with pytest.raises(HookError):
        await execute_hooks(tmp_path, action, tmp_path, 'cp', 'old', 'new', 'sha1', 'sha2', 'date')
    mock_run.assert_called_once()


@pytest.mark.parametrize(
    ('auto_update', 'debug', 'development', 'git', 'keep_old', 'progress', 'exclude',
     'package_names', 'working_dir', 'repo_root', 'repo_name', 'should_raise', 'expected_code'),
    [
        # Auto update, but not writable dir
        (True, False, False, False, False, False, (), (), None, '/repo', 'repo', True, None),
        # Not inside a repo
        (False, False, False, False, False, False, (), (), None, None, None, True, None),
        # Git enabled, but not auto_update
        (False, False, False, True, False, False, (), (), None, '/repo', 'repo', True, None),
        # Git enabled, auto_update, but .git missing
        (True, False, False, True, False, False, (), (), None, '/repo', 'repo', True, None)
    ])
def test_main_various_paths(mocker: MockerFixture, runner: CliRunner, auto_update: bool,
                            debug: bool, development: bool, git: bool, keep_old: bool,
                            progress: bool, exclude: tuple[str, ...],
                            package_names: tuple[str, ...], working_dir: Any, repo_root: str | None,
                            repo_name: str, should_raise: bool, expected_code: int | None) -> None:
    mocker.patch('livecheck.main.chdir')
    mocker.patch('livecheck.main.setup_logging')
    mocker.patch('livecheck.main.gather_settings', return_value=mocker.Mock())
    mocker.patch('livecheck.main.get_props', return_value=[])
    mocker.patch('livecheck.main.log')
    mocker.patch('livecheck.main.digest_ebuild')
    mocker.patch('livecheck.main.execute_hooks')
    mocker.patch('livecheck.main.compare_versions', return_value=False)
    mocker.patch('livecheck.main.remove_leading_zeros', side_effect=lambda v: v)
    mocker.patch('livecheck.main.catpkg_catpkgsplit',
                 return_value=('cat/pkg', 'cat', 'pkg', '1.0.0'))
    mocker.patch('livecheck.main.catpkgsplit2', return_value=('cat', 'pkg', '1.0.0', 'r0'))
    mocker.patch('livecheck.main.str_version', side_effect=lambda v, _: v)
    mocker.patch('livecheck.main.get_old_sha', return_value='')
    mocker.patch('livecheck.main.replace_date_in_ebuild', side_effect=lambda v, _, __: v)
    mocker.patch('livecheck.main.process_submodules', side_effect=lambda *a, **_: a[1])
    mocker.patch('livecheck.main.is_sha', return_value=True)
    mocker.patch('livecheck.main.get_aux',
                 new_callable=mocker.AsyncMock,
                 return_value=['https://homepage'])
    mocker.patch('livecheck.main.get_fetch_map', new_callable=mocker.AsyncMock, return_value={})
    mock_async_proc = mocker.AsyncMock()
    mock_async_proc.wait = mocker.AsyncMock(return_value=0)
    mocker.patch('livecheck.main.asyncio.create_subprocess_exec', return_value=mock_async_proc)

    def fake_os_access(path: Path | str, mode: int) -> bool:
        if auto_update and not git and not isinstance(path, str):
            return False
        if isinstance(path, str) and '.git' in path:
            return 'not-writable' not in path
        return True

    mocker.patch('os.access', side_effect=fake_os_access)
    mock_path = mocker.patch('pathlib.Path.is_dir')
    if git and auto_update:
        mock_path.side_effect = lambda self=None: '.git' in str(self)
    else:
        mock_path.return_value = True
    mock_get_repo = mocker.patch('livecheck.main.get_repository_root_if_inside')
    if repo_root is not None:
        mock_get_repo.return_value = (repo_root, repo_name)
    else:
        mock_get_repo.return_value = (None, None)

    def fake_check_program(prog: str, args: Any) -> bool:
        if prog == 'git':
            return 'git-not-installed' not in (repo_root or '')
        if prog == 'pkgdev':
            return 'pkg-dev-not-installed' not in (repo_root or '')
        return True

    mocker.patch('livecheck.main.check_program', side_effect=fake_check_program)
    if not should_raise:
        mocker.patch('livecheck.main.get_props',
                     return_value=[('cat', 'pkg', '1.0.0', '1.0.1', '', '', '')])
    args = []
    if auto_update:
        args.append('--auto-update')
    if debug:
        args.append('--debug')
    if development:
        args.append('--development')
    if git:
        args.append('--git')
    if keep_old:
        args.append('--keep-old')
    if progress:
        args.append('--progress')
    if working_dir:
        args.extend(['--working-dir', working_dir])
    for ex in exclude:
        args.extend(['--exclude', ex])
    if package_names:
        args.extend(package_names)

    if should_raise:
        result = runner.invoke(main, args)
        assert result.exit_code != 0
    else:
        result = runner.invoke(main, args)
        assert result.exit_code == expected_code


def test_main_calls_get_props_and_do_main(mocker: MockerFixture, runner: CliRunner,
                                          tmp_path: Path) -> None:
    mock_settings = mocker.Mock()
    mocker.patch('livecheck.main.chdir')
    mock_setup_logging = mocker.patch('livecheck.main.setup_logging')
    mocker.patch('livecheck.main.gather_settings', return_value=mock_settings)
    mocker.patch('livecheck.main.get_repository_root_if_inside',
                 return_value=(str(tmp_path), 'repo'))
    mocker.patch('os.access', return_value=True)
    mocker.patch('pathlib.Path.is_dir', return_value=True)
    mocker.patch('livecheck.main.check_program', return_value=True)
    mock_do_main = mocker.patch('livecheck.main.do_main')
    mocker.patch('livecheck.main.get_props',
                 return_value=[('cat', 'pkg', '1.0.0', '1.0.1', 'sha', 'date', 'url'),
                               ('cat2', 'pkg2', '2.0.0', '2.0.1', 'sha2', 'date2', 'url2')])
    result = runner.invoke(
        main, ['--auto-update', '--working-dir',
               str(tmp_path), 'cat/pkg', 'cat2/pkg2'])
    assert result.exit_code == 0
    mock_setup_logging.assert_called_once()
    assert mock_setup_logging.call_args.kwargs.get('debug') is False
    assert mock_setup_logging.call_args.kwargs.get('no_color') is True
    assert mock_do_main.call_count == 2
    mock_do_main.assert_any_call(cat='cat',
                                 pkg='pkg',
                                 ebuild_version='1.0.0',
                                 last_version='1.0.1',
                                 top_hash='sha',
                                 hash_date='date',
                                 url='url',
                                 search_dir=tmp_path,
                                 settings=mock_settings,
                                 hook_dir=None)
    mock_do_main.assert_any_call(cat='cat2',
                                 pkg='pkg2',
                                 ebuild_version='2.0.0',
                                 last_version='2.0.1',
                                 top_hash='sha2',
                                 hash_date='date2',
                                 url='url2',
                                 search_dir=tmp_path,
                                 settings=mock_settings,
                                 hook_dir=None)


@pytest.mark.parametrize('git', [False, True])
@pytest.mark.parametrize('parallel', [1, 3])
def test_main_update_concurrency(mocker: MockerFixture, runner: CliRunner, tmp_path: Path,
                                 parallel: int, *, git: bool) -> None:
    settings = LivecheckSettings()
    mocker.patch('livecheck.main.chdir')
    mocker.patch('livecheck.main.setup_logging')
    mocker.patch('livecheck.main.gather_settings', return_value=settings)
    mocker.patch('livecheck.main.get_repository_root_if_inside',
                 return_value=(str(tmp_path), 'repo'))
    mocker.patch('os.access', return_value=True)
    mocker.patch('pathlib.Path.is_dir', return_value=True)
    mocker.patch('livecheck.main.check_program', return_value=True)
    props = mocker.patch('livecheck.main.get_props',
                         return_value=[('cat', pkg, '1.0', '2.0', '', '', '')
                                       for pkg in ('first', 'second', 'third')])
    active = maximum = 0

    async def update(**_: Any) -> None:
        nonlocal active, maximum
        active += 1
        maximum = max(maximum, active)
        await asyncio.sleep(0)
        active -= 1

    process = mocker.patch('livecheck.main.do_main', side_effect=update)
    result = runner.invoke(main, [
        '--auto-update', '--working-dir',
        str(tmp_path), '--parallel',
        str(parallel), *(['--git'] if git else [])
    ])

    assert result.exit_code == 0
    assert process.await_count == 3
    assert maximum == (1 if git else parallel)
    assert props.call_args.kwargs['parallel'] == parallel


def test_main_continues_after_package_failure(mocker: MockerFixture, runner: CliRunner,
                                              tmp_path: Path, caplog: LogCaptureFixture) -> None:
    mock_settings = mocker.Mock()
    mocker.patch('livecheck.main.chdir')
    mocker.patch('livecheck.main.setup_logging')
    mocker.patch('livecheck.main.gather_settings', return_value=mock_settings)
    mocker.patch('livecheck.main.get_repository_root_if_inside',
                 return_value=(str(tmp_path), 'repo'))
    mocker.patch('os.access', return_value=True)
    mocker.patch('pathlib.Path.is_dir', return_value=True)
    mocker.patch('livecheck.main.check_program', return_value=True)

    def fake_do_main(*, cat: str, **_: Any) -> None:
        if cat == 'cat':
            msg = 'boom'
            raise HookError(msg)

    mock_do_main = mocker.patch('livecheck.main.do_main', side_effect=fake_do_main)
    mocker.patch('livecheck.main.get_props',
                 return_value=[('cat', 'pkg', '1.0.0', '1.0.1', 'sha', 'date', 'url'),
                               ('cat2', 'pkg2', '2.0.0', '2.0.1', 'sha2', 'date2', 'url2')])
    result = runner.invoke(
        main, ['--auto-update', '--working-dir',
               str(tmp_path), 'cat/pkg', 'cat2/pkg2'])
    assert result.exit_code == 0
    assert mock_do_main.call_count == 2
    errors = [record for record in caplog.records if record.levelno == logging.ERROR]
    assert len(errors) == 1
    assert 'boom' in errors[0].getMessage()
    assert 'cat/pkg' in errors[0].getMessage()
    assert errors[0].exc_info is None
    mock_do_main.assert_any_call(cat='cat2',
                                 pkg='pkg2',
                                 ebuild_version='2.0.0',
                                 last_version='2.0.1',
                                 top_hash='sha2',
                                 hash_date='date2',
                                 url='url2',
                                 search_dir=tmp_path,
                                 settings=mock_settings,
                                 hook_dir=None)


@pytest.mark.parametrize('parallel', [1, 3])
@pytest.mark.parametrize('failed_packages', [(), ('first',), ('first', 'second', 'third')])
def test_main_processes_successful_detections_and_reports_failures(
        mocker: MockerFixture, runner: CliRunner, tmp_path: Path, caplog: LogCaptureFixture,
        parallel: int, failed_packages: tuple[str, ...]) -> None:
    packages = ('first', 'second', 'third')
    settings = LivecheckSettings(type_packages={f'cat/{pkg}': 'davinci' for pkg in packages})
    mocker.patch('livecheck.main.chdir')
    mocker.patch('livecheck.main.setup_logging')
    mocker.patch('livecheck.main.gather_settings', return_value=settings)
    mocker.patch('livecheck.main.get_repository_root_if_inside',
                 return_value=(str(tmp_path), 'repo'))
    mocker.patch('livecheck.main.get_highest_matches',
                 return_value=[f'cat/{pkg}-1.0' for pkg in packages])
    mocker.patch('livecheck.main.get_src_uris', return_value=())
    mocker.patch('livecheck.main.get_egit_repo', return_value=('', ''))
    valid_response = mocker.Mock()
    valid_response.json.return_value = {'linux': {'major': 2, 'minor': 0, 'releaseNum': 0}}
    invalid_response = mocker.Mock()
    invalid_response.json.return_value = {}
    fetch = mocker.patch('livecheck.special.davinci.get_content',
                         side_effect=lambda url: invalid_response
                         if url.split('/')[-2] in failed_packages else valid_response)
    process = mocker.patch('livecheck.main.do_main')
    close = mocker.patch('livecheck.main.close_sessions')

    result = runner.invoke(main, [
        '--working-dir',
        str(tmp_path), '--parallel',
        str(parallel), *(f'cat/{pkg}' for pkg in packages)
    ])

    assert result.exit_code == (1 if failed_packages else 0)
    assert 'Traceback' not in result.output
    assert fetch.await_count == 3
    assert [call.kwargs['pkg'] for call in process.await_args_list] == [
        pkg for pkg in packages if pkg not in failed_packages
    ]
    for pkg in failed_packages:
        assert any(record.levelno == logging.ERROR and f'cat/{pkg}-1.0' in record.message
                   for record in caplog.records)
    close.assert_awaited_once()


def test_main_unexpected_error_continues_but_exits_nonzero(mocker: MockerFixture, runner: CliRunner,
                                                           tmp_path: Path,
                                                           caplog: LogCaptureFixture) -> None:
    mock_settings = mocker.Mock()
    mocker.patch('livecheck.main.chdir')
    mocker.patch('livecheck.main.setup_logging')
    mocker.patch('livecheck.main.gather_settings', return_value=mock_settings)
    mocker.patch('livecheck.main.get_repository_root_if_inside',
                 return_value=(str(tmp_path), 'repo'))
    mocker.patch('os.access', return_value=True)
    mocker.patch('pathlib.Path.is_dir', return_value=True)
    mocker.patch('livecheck.main.check_program', return_value=True)

    def fake_do_main(*, cat: str, **_: Any) -> None:
        if cat == 'cat':
            msg = 'boom'
            raise RuntimeError(msg)

    mock_do_main = mocker.patch('livecheck.main.do_main', side_effect=fake_do_main)
    mocker.patch('livecheck.main.get_props',
                 return_value=[('cat', 'pkg', '1.0.0', '1.0.1', 'sha', 'date', 'url'),
                               ('cat2', 'pkg2', '2.0.0', '2.0.1', 'sha2', 'date2', 'url2')])
    result = runner.invoke(
        main, ['--auto-update', '--working-dir',
               str(tmp_path), 'cat/pkg', 'cat2/pkg2'])
    assert result.exit_code == 1
    assert mock_do_main.call_count == 2
    errors = [record for record in caplog.records if record.levelno == logging.ERROR]
    assert len(errors) == 1
    assert 'cat/pkg' in errors[0].getMessage()
    assert errors[0].exc_info is not None
    mock_do_main.assert_any_call(cat='cat2',
                                 pkg='pkg2',
                                 ebuild_version='2.0.0',
                                 last_version='2.0.1',
                                 top_hash='sha2',
                                 hash_date='date2',
                                 url='url2',
                                 search_dir=tmp_path,
                                 settings=mock_settings,
                                 hook_dir=None)


def test_main_failed_update_continues_but_exits_nonzero(mocker: MockerFixture, runner: CliRunner,
                                                        tmp_path: Path,
                                                        caplog: LogCaptureFixture) -> None:
    mocker.patch('livecheck.main.chdir')
    mocker.patch('livecheck.main.setup_logging')
    mocker.patch('livecheck.main.gather_settings', return_value=mocker.Mock())
    mocker.patch('livecheck.main.get_repository_root_if_inside',
                 return_value=(str(tmp_path), 'repo'))
    mocker.patch('os.access', return_value=True)

    def fake_do_main(*, cat: str, **_: Any) -> None:
        if cat == 'cat':
            msg = 'Error digesting `pkg-1.0.1.ebuild`.'
            raise UpdateError(msg)

    mock_do_main = mocker.patch('livecheck.main.do_main', side_effect=fake_do_main)
    mocker.patch('livecheck.main.get_props',
                 return_value=[('cat', 'pkg', '1.0.0', '1.0.1', 'sha', 'date', 'url'),
                               ('cat2', 'pkg2', '2.0.0', '2.0.1', 'sha2', 'date2', 'url2')])
    result = runner.invoke(
        main, ['--auto-update', '--working-dir',
               str(tmp_path), 'cat/pkg', 'cat2/pkg2'])
    assert result.exit_code == 1
    assert mock_do_main.call_count == 2
    assert all(record.exc_info is None for record in caplog.records)


def test_main_exclude_logs_message(mocker: MockerFixture, runner: CliRunner, tmp_path: Path,
                                   caplog: LogCaptureFixture) -> None:
    mocker.patch('livecheck.main.chdir')
    mocker.patch('livecheck.main.setup_logging')
    mocker.patch('livecheck.main.gather_settings')
    mocker.patch('livecheck.main.get_props')
    mocker.patch('livecheck.main.get_repository_root_if_inside',
                 return_value=(str(tmp_path), 'repo'))
    mocker.patch('livecheck.main.os.access', return_value=True)
    mocker.patch('livecheck.main.Path.is_dir', return_value=True)
    mocker.patch('livecheck.main.check_program', return_value=True)
    with caplog.at_level(logging.DEBUG):
        result = runner.invoke(main, ['--exclude', 'cat/pkg', '--exclude', 'cat2/pkg2'])
    assert result.exit_code == 0
    assert 'Excluding cat/pkg, cat2/pkg2.' in caplog.messages


def test_main_rejects_dist_github_flags_used_alone(mocker: MockerFixture, runner: CliRunner,
                                                   tmp_path: Path) -> None:
    mocker.patch('livecheck.main.chdir')
    mocker.patch('livecheck.main.setup_logging')
    mocker.patch('livecheck.main.gather_settings')
    mocker.patch('livecheck.main.get_repository_root_if_inside',
                 return_value=(str(tmp_path), 'repo'))
    mocker.patch('livecheck.main.os.access', return_value=True)
    result = runner.invoke(
        main, ['--dist-github-repository', 'Tatsh/livecheck', '--working-dir',
               str(tmp_path)])
    assert result.exit_code != 0
    assert '`--dist-github-repository` and `--dist-github-release` must be used together.' in (
        result.output)


def test_main_git_check_program_git(mocker: MockerFixture, runner: CliRunner, tmp_path: Path,
                                    caplog: LogCaptureFixture) -> None:
    mocker.patch('livecheck.main.chdir')
    mocker.patch('livecheck.main.setup_logging')
    mocker.patch('livecheck.main.gather_settings')
    mocker.patch('livecheck.main.get_props')
    mocker.patch('livecheck.main.get_repository_root_if_inside',
                 return_value=(str(tmp_path), 'repo'))
    mocker.patch('livecheck.main.os.access', return_value=True)
    mocker.patch('livecheck.main.Path.is_dir', return_value=True)
    mocker.patch('livecheck.main.check_program', return_value=False)
    result = runner.invoke(main, ['--git', '--auto-update', '--working-dir', str(tmp_path)])
    assert result.exit_code != 0
    assert 'Git is not installed.' in caplog.messages


def test_main_handles_exception_in_get_props(mocker: MockerFixture, runner: CliRunner,
                                             tmp_path: Path) -> None:
    mocker.patch('livecheck.main.chdir')
    mocker.patch('livecheck.main.setup_logging')
    mocker.patch('livecheck.main.gather_settings')
    mocker.patch('livecheck.main.get_repository_root_if_inside',
                 return_value=(str(tmp_path), 'repo'))
    mocker.patch('os.access', return_value=True)
    mocker.patch('pathlib.Path.is_dir', return_value=True)
    mocker.patch('livecheck.main.check_program', return_value=True)
    mocker.patch('livecheck.main.get_props', side_effect=Exception('fail'))
    result = runner.invoke(main, ['--working-dir', str(tmp_path)])
    assert result.exit_code != 0


def test_main_auto_update_git_happy_path(mocker: MockerFixture, runner: CliRunner,
                                         tmp_path: Path) -> None:
    mock_settings = mocker.Mock()
    mocker.patch('livecheck.main.chdir')
    mocker.patch('livecheck.main.setup_logging')
    mocker.patch('livecheck.main.gather_settings', return_value=mock_settings)
    mocker.patch('livecheck.main.get_repository_root_if_inside',
                 return_value=(str(tmp_path), 'repo'))
    mocker.patch('os.access', return_value=True)
    mocker.patch('pathlib.Path.is_dir', return_value=True)
    mocker.patch('livecheck.main.check_program', return_value=True)
    mock_do_main = mocker.patch('livecheck.main.do_main')
    mocker.patch('livecheck.main.get_props',
                 return_value=[('cat', 'pkg', '1.0.0', '1.0.1', 'sha', 'date', 'url')])
    args = ['--auto-update', '--git', '--working-dir', str(tmp_path), 'cat/pkg']
    result = runner.invoke(main, args)
    assert result.exit_code == 0
    mock_do_main.assert_called_once_with(cat='cat',
                                         pkg='pkg',
                                         ebuild_version='1.0.0',
                                         last_version='1.0.1',
                                         top_hash='sha',
                                         hash_date='date',
                                         url='url',
                                         search_dir=tmp_path,
                                         settings=mock_settings,
                                         hook_dir=None)


def test_main_auto_update_git_missing_git_dir(mocker: MockerFixture, runner: CliRunner,
                                              tmp_path: Path) -> None:
    mocker.patch('livecheck.main.chdir')
    mocker.patch('livecheck.main.setup_logging')
    mocker.patch('livecheck.main.gather_settings')
    mocker.patch('livecheck.main.get_repository_root_if_inside',
                 return_value=(str(tmp_path), 'repo'))
    mocker.patch('os.access', return_value=True)
    mocker.patch('pathlib.Path.is_dir', side_effect=lambda _=None: False)
    mocker.patch('livecheck.main.check_program', return_value=True)
    args = ['--auto-update', '--git', '--working-dir', str(tmp_path), 'cat/pkg']
    result = runner.invoke(main, args)
    assert result.exit_code != 0


def test_main_auto_update_git_git_not_installed(mocker: MockerFixture, runner: CliRunner,
                                                tmp_path: Path) -> None:
    mocker.patch('livecheck.main.chdir')
    mocker.patch('livecheck.main.setup_logging')
    mocker.patch('livecheck.main.gather_settings')
    mocker.patch('livecheck.main.get_repository_root_if_inside',
                 return_value=(str(tmp_path), 'repo'))
    mocker.patch('os.access', return_value=True)
    mocker.patch('pathlib.Path.is_dir', return_value=True)
    mocker.patch('livecheck.main.check_program', side_effect=lambda prog, _: prog != 'git')
    args = ['--auto-update', '--git', '--working-dir', str(tmp_path), 'cat/pkg']
    result = runner.invoke(main, args)
    assert result.exit_code != 0


def test_main_auto_update_git_git_dir_not_writable(mocker: MockerFixture, runner: CliRunner,
                                                   tmp_path: Path) -> None:
    mocker.patch('livecheck.main.chdir')
    mocker.patch('livecheck.main.setup_logging')
    mocker.patch('livecheck.main.gather_settings')
    mocker.patch('livecheck.main.get_repository_root_if_inside',
                 return_value=(str(tmp_path), 'repo'))

    def fake_os_access(path: Path, mode: int) -> bool:
        return '.git' not in str(path)

    mocker.patch('os.access', side_effect=fake_os_access)
    mocker.patch('pathlib.Path.is_dir', return_value=True)
    mocker.patch('livecheck.main.check_program', return_value=True)
    args = ['--auto-update', '--git', '--working-dir', str(tmp_path), 'cat/pkg']
    result = runner.invoke(main, args)
    assert result.exit_code != 0


def test_main_auto_update_git_pkgdev_not_installed(mocker: MockerFixture, runner: CliRunner,
                                                   tmp_path: Path) -> None:
    mocker.patch('livecheck.main.chdir')
    mocker.patch('livecheck.main.setup_logging')
    mocker.patch('livecheck.main.gather_settings')
    mocker.patch('livecheck.main.get_repository_root_if_inside',
                 return_value=(str(tmp_path), 'repo'))
    mocker.patch('os.access', return_value=True)
    mocker.patch('pathlib.Path.is_dir', return_value=True)

    def fake_check_program(prog: str, args: Any) -> bool:
        if prog == 'git':
            return True
        return prog != 'pkgdev'

    mocker.patch('livecheck.main.check_program', side_effect=fake_check_program)
    args = ['--auto-update', '--git', '--working-dir', str(tmp_path), 'cat/pkg']
    result = runner.invoke(main, args)
    assert result.exit_code != 0


def test_main_handles_exception_in_do_main(mocker: MockerFixture, runner: CliRunner,
                                           tmp_path: Path) -> None:
    mock_settings = mocker.Mock()
    mocker.patch('livecheck.main.chdir')
    mocker.patch('livecheck.main.setup_logging')
    mocker.patch('livecheck.main.gather_settings', return_value=mock_settings)
    mocker.patch('livecheck.main.get_repository_root_if_inside',
                 return_value=(str(tmp_path), 'repo'))
    mocker.patch('os.access', return_value=True)
    mocker.patch('pathlib.Path.is_dir', return_value=True)
    mocker.patch('livecheck.main.check_program', return_value=True)
    mocker.patch('livecheck.main.get_props',
                 return_value=[('cat', 'pkg', '1.0.0', '1.0.1', 'sha', 'date', 'url')])
    mock_do_main = mocker.patch('livecheck.main.do_main', side_effect=Exception('fail in do_main'))
    args = ['--auto-update', '--working-dir', str(tmp_path), 'cat/pkg']
    result = runner.invoke(main, args)
    assert result.exit_code != 0
    assert mock_do_main.called


@pytest.mark.asyncio
async def test_get_props_type_location_checksum_calls_get_latest_location_checksum_package(
        mocker: MockerFixture, fake_repo: Path, mock_settings2: Mock) -> None:
    mock_settings2.type_packages = {'cat/pkg': 'location+hash-check'}
    mock_settings2.custom_livechecks = {'cat/pkg': ('https://redirect.example.com', '')}
    mock_settings2.request_headers = {'cat/pkg': {'Referer': 'https://example.com'}}
    mock_settings2.request_params = {'cat/pkg': {'agree': 'Yes'}}
    mocker.patch('livecheck.main.get_highest_matches', return_value=['cat/pkg-1.0.0'])
    mocker.patch('livecheck.main.catpkg_catpkgsplit',
                 return_value=('cat/pkg', 'cat', 'pkg', '1.0.0'))
    mocker.patch('livecheck.main.get_src_uris',
                 return_value=('https://example.com/pkg-1.0.0.tar.gz',))
    mocker.patch('livecheck.main.get_egit_repo', return_value=('', ''))
    mocker.patch('livecheck.main.get_old_sha', return_value='')
    mocker.patch('livecheck.main.catpkgsplit2', return_value=('cat', 'pkg', '1.0.0', 'r0'))
    mocker.patch('livecheck.main.compare_versions', return_value=True)
    mocker.patch('livecheck.main.remove_leading_zeros', side_effect=lambda v: v)
    mocker.patch('livecheck.main.get_aux',
                 new_callable=mocker.AsyncMock,
                 return_value=['https://homepage'])
    mocker.patch('livecheck.main.log')
    mock_get_latest_location_checksum_package = mocker.patch(
        'livecheck.main.get_latest_location_checksum_package',
        return_value=('loc_ver', 'loc_date', 'loc_url'))
    results = await get_props(exclude=[],
                              names=['cat/pkg'],
                              repo_root=fake_repo,
                              search_dir=fake_repo,
                              settings=mock_settings2)
    assert results == [('cat', 'pkg', '1.0.0', 'loc_ver', '', 'loc_date', 'loc_url')]
    mock_get_latest_location_checksum_package.assert_called_once_with(
        'https://redirect.example.com',
        'cat/pkg-1.0.0',
        str(fake_repo),
        headers={'Referer': 'https://example.com'},
        params={'agree': 'Yes'})


def test_get_old_sha_bare_hex_string(tmp_path: Path) -> None:
    content = ('EAPI=8\n'
               'S="${WORKDIR}/tempy-fb0db0841e097de4ed819066a45933748172e02a"\n')
    ebuild_path = tmp_path / 'test.ebuild'
    ebuild_path.write_text(content, encoding='utf-8')
    result = get_old_sha(ebuild_path, '')
    assert result == 'fb0db0841e097de4ed819066a45933748172e02a'


def test_get_old_sha_named_preferred_over_bare(tmp_path: Path) -> None:
    content = ('EAPI=8\n'
               'S="${WORKDIR}/tempy-fb0db0841e097de4ed819066a45933748172e02a"\n'
               'SHA="aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"\n')
    ebuild_path = tmp_path / 'test.ebuild'
    ebuild_path.write_text(content, encoding='utf-8')
    result = get_old_sha(ebuild_path, '')
    assert result == 'aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa'


@pytest.mark.parametrize(
    ('ebuild_content', 'url', 'expected'),
    [
        # The commit of the repository under check is part of its own URL.
        (('EAPI=8\n'
          'SRC_URI="mirror+https://github.com/owner/repo/archive/'
          'aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa.tar.gz"\n'),
         'https://github.com/owner/repo.git', 'aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa'),
        # The commit of the repository under check is held in a variable.
        (('EAPI=8\n'
          'MY_COMMIT="bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"\n'
          'SRC_URI="https://github.com/owner/repo/archive/${MY_COMMIT}.tar.gz -> ${P}.tar.gz"\n'),
         'https://github.com/owner/repo', 'bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb'),
        # The repository under check is pinned by tag while another one is pinned by commit.
        (('EAPI=8\n'
          'DEP_COMMIT="cccccccccccccccccccccccccccccccccccccccc"\n'
          'SRC_URI="https://github.com/owner/repo/archive/refs/tags/${PV}.tar.gz -> ${P}.tar.gz\n'
          '\thttps://github.com/other/dep/archive/${DEP_COMMIT}.tar.gz -> dep.tar.gz"\n'),
         'https://github.com/owner/repo', ''),
        # The ebuild does not reference the repository under check at all.
        (('EAPI=8\n'
          'SRC_URI="https://github.com/other/dep/archive/'
          'dddddddddddddddddddddddddddddddddddddddd.tar.gz"\n'
          'SHA="eeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeee"\n'), 'https://github.com/owner/repo',
         'eeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeee'),
        # Only the homepage names the repository, so the named variable is used.
        (('EAPI=8\n'
          'HOMEPAGE="https://github.com/owner/repo"\n'
          'LIBRETRO_COMMIT_SHA="1111111111111111111111111111111111111111"\n'),
         'https://github.com/owner/repo', '1111111111111111111111111111111111111111'),
        # The SRC_URI spells the repository with a variable the URL match cannot expand.
        (('EAPI=8\n'
          'HOMEPAGE="https://github.com/owner/Repo"\n'
          'SHA="2222222222222222222222222222222222222222"\n'
          'SRC_URI="https://github.com/owner/${MY_PN}/archive/${SHA}.tar.gz"\n'),
         'https://github.com/owner/Repo', '2222222222222222222222222222222222222222'),
        # The URL does not name a repository, so the named variable is used.
        (('EAPI=8\n'
          'SRC_URI="https://github.com/owner/repo/archive/refs/tags/${PV}.tar.gz"\n'
          'SHA="ffffffffffffffffffffffffffffffffffffffff"\n'), 'https://example.com',
         'ffffffffffffffffffffffffffffffffffffffff')
    ])
def test_get_old_sha_multiple_repositories(tmp_path: Path, ebuild_content: str, url: str,
                                           expected: str) -> None:
    ebuild_path = tmp_path / 'test.ebuild'
    ebuild_path.write_text(ebuild_content, encoding='utf-8')
    assert get_old_sha(ebuild_path, url) == expected


@pytest.mark.parametrize('egit_uri',
                         ['https://github.com/${PN}/${PN}', 'https://github.com/composer/composer'])
def test_get_old_sha_uses_egit_commit_of_checked_repository(tmp_path: Path, egit_uri: str) -> None:
    ebuild = tmp_path / 'dev-php' / 'composer' / 'composer-2.10.3.ebuild'
    ebuild.parent.mkdir(parents=True)
    ebuild.write_text(('EAPI=8\n'
                       'HOMEPAGE="https://github.com/composer/composer"\n'
                       'SRC_URI="https://example.com/dist/${P}-vendor.tar.xz"\n'
                       f'EGIT_REPO_URI="{egit_uri}"\n'
                       'EGIT_COMMIT="f0de0bf90226853b841672f086d8b58b02332504"\n'),
                      encoding='utf-8')
    assert get_old_sha(
        ebuild,
        'https://github.com/composer/composer') == ('f0de0bf90226853b841672f086d8b58b02332504')


@pytest.mark.asyncio
async def test_process_submodules_3tuple_success(mocker: MockerFixture) -> None:
    mocker.patch('livecheck.main.SUBMODULES',
                 {'foo': [('nested/path', 'NESTED_SHA', 'parent/submod')]})
    mock_get_content = mocker.patch('livecheck.main.get_content')
    parent_response = mocker.Mock(ok=True,
                                  json=lambda: {
                                      'sha': 'parentsha123',
                                      'submodule_git_url': 'https://github.com/other/repo.git'
                                  })
    nested_response = mocker.Mock(ok=True, json=lambda: {'sha': 'nestedsha456'})
    mock_get_content.side_effect = [parent_response, nested_response]
    contents = 'NESTED_SHA="old_sha"\n'
    repo_uri = 'https://api.github.com/repos/org/repo'
    mocker.patch('livecheck.main.urlparse',
                 side_effect=lambda u: mocker.Mock(path='/org/repo'
                                                   if 'org/repo' in u else '/other/repo'))
    result = await process_submodules('foo', 'main', contents, repo_uri)
    assert result == 'NESTED_SHA="nestedsha456"\n'


@pytest.mark.asyncio
async def test_process_submodules_3tuple_parent_not_ok(mocker: MockerFixture) -> None:
    mocker.patch('livecheck.main.SUBMODULES',
                 {'foo': [('nested/path', 'NESTED_SHA', 'parent/submod')]})
    mock_get_content = mocker.patch('livecheck.main.get_content')
    mock_get_content.return_value = mocker.Mock(ok=False)
    contents = 'NESTED_SHA="old_sha"\n'
    repo_uri = 'https://api.github.com/repos/org/repo'
    mocker.patch('livecheck.main.urlparse', return_value=mocker.Mock(path='/org/repo'))
    result = await process_submodules('foo', 'main', contents, repo_uri)
    assert result == contents


@pytest.mark.asyncio
async def test_process_submodules_3tuple_no_submodule_git_url(mocker: MockerFixture) -> None:
    mocker.patch('livecheck.main.SUBMODULES',
                 {'foo': [('nested/path', 'NESTED_SHA', 'parent/submod')]})
    mock_get_content = mocker.patch('livecheck.main.get_content')
    parent_response = mocker.Mock(ok=True, json=lambda: {'sha': 'parentsha123'})
    mock_get_content.return_value = parent_response
    contents = 'NESTED_SHA="old_sha"\n'
    repo_uri = 'https://api.github.com/repos/org/repo'
    mocker.patch('livecheck.main.urlparse', return_value=mocker.Mock(path='/org/repo'))
    result = await process_submodules('foo', 'main', contents, repo_uri)
    assert result == contents


@pytest.mark.asyncio
async def test_do_main_sha_40_char_replacement(mocker: MockerFixture, tmp_path: Path,
                                               mock_settings: Mock) -> None:
    cat = 'cat'
    pkg = 'pkg'
    ebuild_version = '1.0.0'
    last_version = '1.0.1'
    old_sha = 'a' * 40
    top_hash = 'b' * 40
    search_dir = tmp_path
    cp = f'{cat}/{pkg}'
    ebuild_path = tmp_path / f'{cat}/{pkg}/{pkg}-1.0.0.ebuild'
    ebuild_path.parent.mkdir(parents=True)
    ebuild_path.write_text(f'SHA="{old_sha}"\nSHORT={old_sha[:7]}\n', encoding='utf-8')
    mock_settings.sha_sources = {}
    mock_settings.auto_update_flag = True
    mocker.patch('livecheck.main.get_old_sha', return_value=old_sha)
    mocker.patch('livecheck.main.replace_date_in_ebuild', side_effect=lambda v, _, __: v)
    mocker.patch('livecheck.main.remove_leading_zeros', side_effect=lambda v: v)
    mocker.patch('livecheck.main.compare_versions', return_value=True)
    mocker.patch('livecheck.main.catpkg_catpkgsplit', return_value=(cp, cat, pkg, last_version))
    mocker.patch('livecheck.main.catpkgsplit2', return_value=(cat, pkg, last_version, 'r0'))
    mocker.patch('livecheck.main.str_version', side_effect=lambda v, _: v)
    mocker.patch('livecheck.main.digest_ebuild', return_value=True)
    mocker.patch('livecheck.main.get_fetch_map', new_callable=mocker.AsyncMock, return_value={})
    mocker.patch('livecheck.main.is_sha', return_value=True)
    mocker.patch('livecheck.main.process_submodules', side_effect=lambda _cp, _ref, c, _u: c)
    mocker.patch('livecheck.main.execute_hooks')
    content = f'SHA="{old_sha}"\nSHORT={old_sha[:7]}\n'
    mock_anyio_path_instance = mocker.AsyncMock()
    mock_anyio_path_instance.read_text = mocker.AsyncMock(return_value=content)
    mock_anyio_path_instance.write_text = mocker.AsyncMock()
    mocker.patch('livecheck.main.AnyioPath', return_value=mock_anyio_path_instance)
    mock_write = mock_anyio_path_instance.write_text
    mocker.patch('livecheck.main.get_aux',
                 new_callable=mocker.AsyncMock,
                 return_value=['https://homepage'])
    mock_async_proc = mocker.AsyncMock()
    mock_async_proc.wait = mocker.AsyncMock(return_value=0)
    mocker.patch('livecheck.main.asyncio.create_subprocess_exec', return_value=mock_async_proc)
    await do_main(cat=cat,
                  ebuild_version=ebuild_version,
                  hash_date='',
                  hook_dir=None,
                  last_version=last_version,
                  pkg=pkg,
                  search_dir=search_dir,
                  settings=mock_settings,
                  top_hash=top_hash,
                  url='https://example.com')
    expected = f'SHA="{top_hash}"\nSHORT={top_hash[:7]}\n'
    mock_write.assert_called_once_with(expected, encoding='utf-8')


@pytest.mark.asyncio
async def test_do_main_pythonhosted_url_replacement(mocker: MockerFixture, tmp_path: Path,
                                                    mock_settings: Mock) -> None:
    cat = 'cat'
    pkg = 'pkg'
    ebuild_version = '1.0.0'
    last_version = '1.0.1'
    search_dir = tmp_path
    cp = f'{cat}/{pkg}'
    old_hash_path = '/packages/aa/bb/cccccccc'
    new_hash_path = '/packages/dd/ee/ffffffff'
    url = f'https://files.pythonhosted.org{new_hash_path}/pkg-1.0.1.tar.gz'
    ebuild_path = tmp_path / f'{cat}/{pkg}/{pkg}-1.0.0.ebuild'
    ebuild_path.parent.mkdir(parents=True)
    ebuild_path.write_text(
        f'SRC_URI="https://files.pythonhosted.org{old_hash_path}/pkg-1.0.0.tar.gz"\n',
        encoding='utf-8')
    mock_settings.sha_sources = {}
    mock_settings.auto_update_flag = True
    mocker.patch('livecheck.main.get_old_sha', return_value='')
    mocker.patch('livecheck.main.replace_date_in_ebuild', side_effect=lambda v, _, __: v)
    mocker.patch('livecheck.main.remove_leading_zeros', side_effect=lambda v: v)
    mocker.patch('livecheck.main.compare_versions', return_value=True)
    mocker.patch('livecheck.main.catpkg_catpkgsplit', return_value=(cp, cat, pkg, last_version))
    mocker.patch('livecheck.main.catpkgsplit2', return_value=(cat, pkg, last_version, 'r0'))
    mocker.patch('livecheck.main.str_version', side_effect=lambda v, _: v)
    mocker.patch('livecheck.main.digest_ebuild', return_value=True)
    mocker.patch('livecheck.main.get_fetch_map', new_callable=mocker.AsyncMock, return_value={})
    mocker.patch('livecheck.main.is_sha', return_value=False)
    mocker.patch('livecheck.main.process_submodules', side_effect=lambda _cp, _ref, c, _u: c)
    mocker.patch('livecheck.main.execute_hooks')
    content = f'SRC_URI="https://files.pythonhosted.org{old_hash_path}/pkg-1.0.0.tar.gz"\n'
    mock_anyio_path_instance = mocker.AsyncMock()
    mock_anyio_path_instance.read_text = mocker.AsyncMock(return_value=content)
    mock_anyio_path_instance.write_text = mocker.AsyncMock()
    mocker.patch('livecheck.main.AnyioPath', return_value=mock_anyio_path_instance)
    mock_write = mock_anyio_path_instance.write_text
    mocker.patch('livecheck.main.get_aux',
                 new_callable=mocker.AsyncMock,
                 return_value=['https://homepage'])
    mock_async_proc = mocker.AsyncMock()
    mock_async_proc.wait = mocker.AsyncMock(return_value=0)
    mocker.patch('livecheck.main.asyncio.create_subprocess_exec', return_value=mock_async_proc)
    await do_main(cat=cat,
                  ebuild_version=ebuild_version,
                  hash_date='',
                  hook_dir=None,
                  last_version=last_version,
                  pkg=pkg,
                  search_dir=search_dir,
                  settings=mock_settings,
                  top_hash='',
                  url=url)
    expected = f'SRC_URI="https://files.pythonhosted.org{new_hash_path}/pkg-1.0.0.tar.gz"\n'
    mock_write.assert_called_once_with(expected, encoding='utf-8')


@pytest.mark.asyncio
async def test_do_main_pythonhosted_url_no_match_in_content(mocker: MockerFixture, tmp_path: Path,
                                                            mock_settings: Mock) -> None:
    cat = 'cat'
    pkg = 'pkg'
    ebuild_version = '1.0.0'
    last_version = '1.0.1'
    search_dir = tmp_path
    cp = f'{cat}/{pkg}'
    url = 'https://files.pythonhosted.org/packages/dd/ee/ffffffff/pkg-1.0.1.tar.gz'
    ebuild_path = tmp_path / f'{cat}/{pkg}/{pkg}-1.0.0.ebuild'
    ebuild_path.parent.mkdir(parents=True)
    ebuild_path.write_text('SRC_URI="https://example.com/pkg-1.0.0.tar.gz"\n', encoding='utf-8')
    mock_settings.sha_sources = {}
    mock_settings.auto_update_flag = True
    mocker.patch('livecheck.main.get_old_sha', return_value='')
    mocker.patch('livecheck.main.replace_date_in_ebuild', side_effect=lambda v, _, __: v)
    mocker.patch('livecheck.main.remove_leading_zeros', side_effect=lambda v: v)
    mocker.patch('livecheck.main.compare_versions', return_value=True)
    mocker.patch('livecheck.main.catpkg_catpkgsplit', return_value=(cp, cat, pkg, last_version))
    mocker.patch('livecheck.main.catpkgsplit2', return_value=(cat, pkg, last_version, 'r0'))
    mocker.patch('livecheck.main.str_version', side_effect=lambda v, _: v)
    mocker.patch('livecheck.main.digest_ebuild', return_value=True)
    mocker.patch('livecheck.main.get_fetch_map', new_callable=mocker.AsyncMock, return_value={})
    mocker.patch('livecheck.main.is_sha', return_value=False)
    mocker.patch('livecheck.main.process_submodules', side_effect=lambda _cp, _ref, c, _u: c)
    mocker.patch('livecheck.main.execute_hooks')
    content = 'SRC_URI="https://example.com/pkg-1.0.0.tar.gz"\n'
    mock_anyio_path_instance = mocker.AsyncMock()
    mock_anyio_path_instance.read_text = mocker.AsyncMock(return_value=content)
    mock_anyio_path_instance.write_text = mocker.AsyncMock()
    mocker.patch('livecheck.main.AnyioPath', return_value=mock_anyio_path_instance)
    mock_write = mock_anyio_path_instance.write_text
    mocker.patch('livecheck.main.get_aux',
                 new_callable=mocker.AsyncMock,
                 return_value=['https://homepage'])
    mock_async_proc = mocker.AsyncMock()
    mock_async_proc.wait = mocker.AsyncMock(return_value=0)
    mocker.patch('livecheck.main.asyncio.create_subprocess_exec', return_value=mock_async_proc)
    await do_main(cat=cat,
                  ebuild_version=ebuild_version,
                  hash_date='',
                  hook_dir=None,
                  last_version=last_version,
                  pkg=pkg,
                  search_dir=search_dir,
                  settings=mock_settings,
                  top_hash='',
                  url=url)
    mock_write.assert_called_once_with(content, encoding='utf-8')


@pytest.mark.asyncio
async def test_get_props_type_ida_free_calls_handler(mocker: MockerFixture, fake_repo: Path,
                                                     mock_settings2: Mock) -> None:
    """Test that TYPE_IDA_FREE calls get_latest_ida_free_package."""
    from livecheck.settings import TYPE_IDA_FREE
    mock_settings2.type_packages = {'dev-util/ida-free': TYPE_IDA_FREE}
    mocker.patch('livecheck.main.get_highest_matches', return_value=['dev-util/ida-free-9.2'])
    mocker.patch('livecheck.main.catpkg_catpkgsplit',
                 return_value=('dev-util/ida-free', 'dev-util', 'ida-free', '9.2'))
    mocker.patch('livecheck.main.get_src_uris',
                 return_value=('https://example.com/ida-9.2.tar.gz',))
    mocker.patch('livecheck.main.get_egit_repo', return_value=('', ''))
    mock_ida_handler = mocker.patch('livecheck.main.get_latest_ida_free_package',
                                    return_value='9.3')
    mocker.patch('livecheck.main.log')
    results = await get_props(search_dir=fake_repo,
                              repo_root=fake_repo,
                              settings=mock_settings2,
                              names=['dev-util/ida-free'],
                              exclude=[])
    # Verify handler was called
    mock_ida_handler.assert_called_once_with('dev-util/ida-free-9.2', mock_settings2)
    # Verify result includes the version from the handler
    assert results == [('dev-util', 'ida-free', '9.2', '9.3', '', '', '')]
