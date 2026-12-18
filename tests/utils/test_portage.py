from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Any, NoReturn
import operator
import re as real_re

from portage import exception  # type: ignore[attr-defined]  # ty: ignore[missing-module-member]
import pytest

from livecheck.utils.portage import (
    accept_version,
    catpkg_catpkgsplit,
    catpkgsplit2,
    compare_versions,
    current_version_result,
    digest_ebuild,
    fetch_ebuild,
    get_aux,
    get_distdir,
    get_fetch_map,
    get_first_src_uri,
    get_highest_matches,
    get_last_version,
    get_repository_catpkgs,
    get_repository_root_if_inside,
    get_src_uris,
    is_version_development,
    mask_version,
    remove_initial_match,
    remove_leading_zeros,
    sanitize_version,
    unpack_ebuild,
)

if TYPE_CHECKING:
    from collections.abc import Collection, Mapping

    from pytest_mock import MockerFixture


@pytest.mark.parametrize(
    ('version', 'expected'),
    [
        (0, '0'),
        ('', ''),
        ('v1.2.3', '1.2.3'),
        ('s1.2.3', '1.2.3'),
        ('1.2.3', '1.2.3'),
        ('1.2.3a', '1.2.3a'),
        ('1.2.3-alpha', '1.2.3_alpha'),
        ('1.2.3-alpha0', '1.2.3_alpha'),
        ('1.2.3-beta1', '1.2.3_beta1'),
        ('1.2.3-beta.1', '1.2.3_beta1'),
        ('1.2.3-rc2', '1.2.3_rc2'),
        ('1.2.3_rc2', '1.2.3_rc2'),
        ('1.2.3 RC 2', '1.2.3_rc2'),
        ('1.2.3-pre', '1.2.3_pre'),
        ('1.2.3-dev', '1.2.3_beta'),
        ('1.2.3-test', '1.2.3_beta'),
        ('1.2.3_test', '1.2.3_beta'),
        ('1.2.3_test 1', '1.2.3_beta1'),
        ('1.2.3p', '1.2.3_p'),
        ('1.2.3-unknown', '1.2.3'),
        ('1.2.3-unknown1', '1.2.3'),
        ('1.2.3-1', '1.2.3.1'),
        ('1.2.3_1', '1.2.3.1'),
        ('1.2.3 1', '1.2.3.1'),
        ('1.2.3-rc', '1.2.3_rc'),
        ('1.2.3-rc-1', '1.2.3_rc1'),
        ('1.0.0-rc.3.2', '1.0.0_rc3_p2'),
        ('1.0.0-beta.1.4', '1.0.0_beta1_p4'),
        ('2.6.1-canary.20261102.3', '2.6.1_pre202611023'),
        ('2022.12.26 2022-12-26 19:55', '2022.12.26'),
        ('2022_12_26 2022-12-26 19:55', '2022.12.26'),
        ('2022-12-26 2022-12-26 19:55', '2022.12.26'),
        ('dosbox 2022-12-26 2022-12-26 19:55', '2022.12.26'),
        ('samba-4.19.7', '4.19.7'),
        ('test-190', '190'),
        ('test 190', '190'),
        ('318.1', '318.1'),
        ('1.2.0.4068', '1.2.0.4068'),
        ('v2015-09-29-license-adobe', '2015.9.29'),
        ('dosbox-x-v2025.01.01', '2025.1.1'),
        ('v0.8.9p10', '0.8.9_p10'),
        ('build_420', '420'),
        ('glabels', ''),
        ('NewBuild25rc1', '25_rc1'),
        ('v1.12.post318', '1.12_p318'),
        ('1.002', '1.002'),
        ('1.3.0-build.4', '1.3.0'),
        ('0.2.tar.gz', '0.2'),
        ('0.8.1-pl5', '0.8.1_p5'),
        ('0.8 patchlevel   6', '0.8_p6'),
        ('0.0.8b2', '0.0.8_beta2'),
        ('0.0.8a5', '0.0.8_alpha5'),
        # PEP 440 keeps the pre-release counter, and PyPI serves files under that spelling
        ('0.1.8b0', '0.1.8_beta0'),
        ('0.65b0', '0.65_beta0'),
        ('2.0a0', '2.0_alpha0'),
        ('1.0rc0', '1.0_rc0'),
        ('1.0-b0', '1.0_beta'),
        ('1.4.1-build.2', '1.4.1'),
        # VapourSynth: filter tags with long unrecognized suffixes (test/dev tags)
        ('R71-limited-api-test1', ''),
        ('R73', '73'),
        ('R73-RC1', '73_rc1'),
        # VapourSynth: an API level is not part of the release version
        ('R55-API3', '55'),
        ('R55-API4-RC4', '55'),
        ('R55-API4-test3', '55'),
        # rpcs3: filter vcpkg dependency tags
        ('vcpkg-v1.0', ''),
        ('vcpkg-prebuilt-v1.0', ''),
        ('v0.0.39', '0.0.39'),
        # A pre-release counter on its own is not a version
        ('beta10', ''),
        ('rc-3', ''),
        ('pre_2', '')
    ])
def test_sanitize_version(version: str, expected: str) -> None:
    assert sanitize_version(version) == expected


@pytest.mark.parametrize(('version', 'repo', 'expected'), [('FFMS2beta10', 'ffms2', ''),
                                                           ('ffms-2.17', 'ffms2', '2.17'),
                                                           ('5.0-RC4', 'ffms2', '5.0_rc4'),
                                                           ('2.40', 'ffms2', '2.40'),
                                                           ('test-190', 'other', '190')])
def test_sanitize_version_with_repo(version: str, repo: str, expected: str) -> None:
    assert sanitize_version(version, repo) == expected


@pytest.mark.parametrize(('version', 'expected'), [('2022.01.06', '2022.1.6'),
                                                   ('24.01.12', '24.1.12'), ('0.0.3', '0.0.3'),
                                                   ('1.0.3-r1', '1.0.3-r1'),
                                                   ('2022-12-26', '2022-12-26'), ('1.0.3', '1.0.3'),
                                                   ('1.2', '1.2'), ('1.222222222', '1.222222222'),
                                                   ('1', '1'), ('0.1.2', '0.1.2'),
                                                   ('24.01.02', '24.1.2')])
def test_remove_leading_zeros(version: str, expected: str) -> None:
    assert remove_leading_zeros(version) == expected


@pytest.mark.parametrize(('cp', 'version', 'restrict_version', 'expected'),
                         [('dev-util/foo', '1.2.3', 'major', 'dev-util/foo:1:'),
                          ('dev-util/foo', '1.2.3', 'minor', 'dev-util/foo:1.2:'),
                          ('dev-util/foo', '1.2.3', 'full', 'dev-util/foo'),
                          ('dev-util/foo', '1.2.3', None, 'dev-util/foo'),
                          ('dev-util/foo', '2.0', 'major', 'dev-util/foo:2:'),
                          ('dev-util/foo', '2.0', 'minor', 'dev-util/foo:2.0:'),
                          ('dev-util/foo', '2.0', 'full', 'dev-util/foo'),
                          ('dev-util/foo', '2.0', '', 'dev-util/foo')])
def test_mask_version(cp: str, version: str, restrict_version: str | None, expected: str) -> None:
    assert mask_version(cp, version, restrict_version) == expected


async def test_get_highest_matches_basic(mocker: MockerFixture) -> None:
    mock_p = mocker.patch('livecheck.utils.portage.P')

    def catpkg_side_effect(atom: str) -> tuple[str, str, str, str]:
        if 'cat/pkg-1.2.3' in atom:
            return ('cat/pkg', 'cat', 'pkg', '1.2.3')
        return ('cat/pkg', 'cat', 'pkg', '1.2.2')

    mocker.patch('livecheck.utils.portage.catpkg_catpkgsplit', side_effect=catpkg_side_effect)
    mock_p.async_xmatch = mocker.AsyncMock()
    mock_p.async_xmatch.return_value = ['cat/pkg-1.2.3', 'cat/pkg-1.2.2']
    mock_p.findname2.return_value = ('cat/pkg-1.2.3', '/repo/root')

    names = ['cat/pkg']
    repo_root = Path('/repo/root')
    dummy_settings = mocker.Mock()
    dummy_settings.restrict_version = {}
    result = await get_highest_matches(names, repo_root, dummy_settings)
    assert result == ['cat/pkg-1.2.3']


async def test_get_highest_matches_no_matches(mocker: MockerFixture) -> None:
    mock_p = mocker.patch('livecheck.utils.portage.P')
    mock_p.async_xmatch = mocker.AsyncMock()
    mock_p.async_xmatch.return_value = []
    names = ['cat/pkg']
    repo_root = Path('/repo/root')
    dummy_settings = mocker.Mock()
    result = await get_highest_matches(names, repo_root, dummy_settings)
    assert result == []


async def test_get_highest_matches_invalid_package_structure(mocker: MockerFixture) -> None:
    mock_p = mocker.patch('livecheck.utils.portage.P')
    mock_p.async_xmatch = mocker.AsyncMock()
    mock_p.async_xmatch.return_value = ['invalid']

    def raise_value_error(x: Any) -> NoReturn:
        msg = 'bad structure'
        raise ValueError(msg)

    mocker.patch('livecheck.utils.portage.catpkg_catpkgsplit', side_effect=raise_value_error)
    names = ['cat/pkg']
    repo_root = Path('/repo/root')
    dummy_settings = mocker.Mock()
    result = await get_highest_matches(names, repo_root, dummy_settings)
    assert result == []


async def test_get_highest_matches_wrong_repo_root(mocker: MockerFixture) -> None:
    mock_p = mocker.patch('livecheck.utils.portage.P')
    mock_p.async_xmatch = mocker.AsyncMock()
    mock_p.async_xmatch.return_value = ['cat/pkg-1.2.3']
    mocker.patch('livecheck.utils.portage.catpkg_catpkgsplit',
                 return_value=('cat/pkg', 'cat', 'pkg', '1.2.3'))
    mock_p.findname2.return_value = ('cat/pkg-1.2.3', '/other/root')
    names = ['cat/pkg']
    repo_root = Path('/repo/root')
    dummy_settings = mocker.Mock()
    result = await get_highest_matches(names, repo_root, dummy_settings)
    assert result == []


async def test_get_highest_matches_ignores_9999(mocker: MockerFixture) -> None:
    mock_p = mocker.patch('livecheck.utils.portage.P')
    mock_p.async_xmatch = mocker.AsyncMock()
    mock_p.async_xmatch.return_value = ['cat/pkg-9999']
    mocker.patch('livecheck.utils.portage.catpkg_catpkgsplit',
                 return_value=('cat/pkg', 'cat', 'pkg', '9999'))
    mock_p.findname2.return_value = ('cat/pkg-9999', '/repo/root')
    names = ['cat/pkg']
    repo_root = Path('/repo/root')
    dummy_settings = mocker.Mock()
    result = await get_highest_matches(names, repo_root, dummy_settings)
    assert result == []


async def test_get_highest_matches_invalid_atom(mocker: MockerFixture) -> None:
    mock_p = mocker.patch('livecheck.utils.portage.P')
    mock_p.async_xmatch = mocker.AsyncMock(side_effect=exception.InvalidAtom('repo/.stray-dir'))
    result = await get_highest_matches(['repo/.stray-dir'], Path('/repo/root'), mocker.Mock())
    assert result == []


async def test_get_highest_matches_single_version_included(mocker: MockerFixture) -> None:
    mock_p = mocker.patch('livecheck.utils.portage.P')
    mock_p.async_xmatch = mocker.AsyncMock()
    mock_p.async_xmatch.return_value = ['cat/pkg-1.2.3']
    mocker.patch('livecheck.utils.portage.catpkg_catpkgsplit',
                 return_value=('cat/pkg', 'cat', 'pkg', '1.2.3'))
    mock_p.findname2.return_value = ('cat/pkg-1.2.3', '/repo/root')
    names = ['cat/pkg']
    repo_root = Path('/repo/root')
    dummy_settings = mocker.Mock()
    dummy_settings.restrict_version = {}
    result = await get_highest_matches(names, repo_root, dummy_settings)
    assert result == ['cat/pkg-1.2.3']


async def test_get_highest_matches_9999_ignored(mocker: MockerFixture) -> None:
    mock_p = mocker.patch('livecheck.utils.portage.P')
    mock_p.async_xmatch = mocker.AsyncMock()
    mock_p.async_xmatch.return_value = ['cat/pkg-1.2.3', 'cat/pkg-9999']

    def catpkg_side_effect(atom: str) -> tuple[str, str, str, str]:
        if '9999' in atom:
            return ('cat/pkg', 'cat', 'pkg', '9999')
        return ('cat/pkg', 'cat', 'pkg', '1.2.3')

    mocker.patch('livecheck.utils.portage.catpkg_catpkgsplit', side_effect=catpkg_side_effect)
    mock_p.findname2.return_value = ('cat/pkg-1.2.3', '/repo/root')
    names = ['cat/pkg']
    repo_root = Path('/repo/root')
    dummy_settings = mocker.Mock()
    dummy_settings.restrict_version = {}
    result = await get_highest_matches(names, repo_root, dummy_settings)
    assert result == ['cat/pkg-1.2.3']


async def test_get_highest_matches_multiple_versions_included(mocker: MockerFixture) -> None:
    mock_p = mocker.patch('livecheck.utils.portage.P')
    mock_p.async_xmatch = mocker.AsyncMock()
    mock_p.async_xmatch.return_value = ['cat/pkg-1.2.3', 'cat/pkg-1.2.2', 'cat/pkg-1.2.1']

    def catpkg_side_effect(atom: str) -> tuple[str, str, str, str]:
        if '1.2.3' in atom:
            return ('cat/pkg', 'cat', 'pkg', '1.2.3')
        if '1.2.2' in atom:
            return ('cat/pkg', 'cat', 'pkg', '1.2.2')
        return ('cat/pkg', 'cat', 'pkg', '1.2.1')

    mocker.patch('livecheck.utils.portage.catpkg_catpkgsplit', side_effect=catpkg_side_effect)
    mock_p.findname2.return_value = ('cat/pkg-1.2.3', '/repo/root')
    names = ['cat/pkg']
    repo_root = Path('/repo/root')
    dummy_settings = mocker.Mock()
    dummy_settings.restrict_version = {}
    result = await get_highest_matches(names, repo_root, dummy_settings)
    assert result == ['cat/pkg-1.2.3']


async def test_get_highest_matches_with_9999_and_multiple_versions(mocker: MockerFixture) -> None:
    mock_p = mocker.patch('livecheck.utils.portage.P')
    mock_p.async_xmatch = mocker.AsyncMock()
    mock_p.async_xmatch.return_value = ['cat/pkg-1.2.3', 'cat/pkg-1.2.2', 'cat/pkg-9999']

    def catpkg_side_effect(atom: str) -> tuple[str, str, str, str]:
        if '9999' in atom:
            return ('cat/pkg', 'cat', 'pkg', '9999')
        if '1.2.3' in atom:
            return ('cat/pkg', 'cat', 'pkg', '1.2.3')
        return ('cat/pkg', 'cat', 'pkg', '1.2.2')

    mocker.patch('livecheck.utils.portage.catpkg_catpkgsplit', side_effect=catpkg_side_effect)
    mock_p.findname2.return_value = ('cat/pkg-1.2.3', '/repo/root')
    names = ['cat/pkg']
    repo_root = Path('/repo/root')
    dummy_settings = mocker.Mock()
    dummy_settings.restrict_version = {}
    result = await get_highest_matches(names, repo_root, dummy_settings)
    assert result == ['cat/pkg-1.2.3']


def test_catpkgsplit2_valid_atom(mocker: MockerFixture) -> None:
    mock_catpkgsplit = mocker.patch('livecheck.utils.portage.catpkgsplit')
    mock_catpkgsplit.return_value = ('cat', 'pkg', '1.2.3', 'r0')
    catpkgsplit2.cache_clear()
    result = catpkgsplit2('cat/pkg-1.2.3')
    assert result == ('cat', 'pkg', '1.2.3', 'r0')


def test_catpkgsplit2_valid_atom_with_revision(mocker: MockerFixture) -> None:
    mock_catpkgsplit = mocker.patch('livecheck.utils.portage.catpkgsplit')
    mock_catpkgsplit.return_value = ('cat', 'pkg', '1.2.3', 'r1')
    catpkgsplit2.cache_clear()
    result = catpkgsplit2('cat/pkg-1.2.3-r1')
    assert result == ('cat', 'pkg', '1.2.3', 'r1')


def test_catpkgsplit2_none_returned(mocker: MockerFixture) -> None:
    mock_catpkgsplit = mocker.patch('livecheck.utils.portage.catpkgsplit')
    mock_catpkgsplit.return_value = None
    catpkgsplit2.cache_clear()
    with pytest.raises(ValueError, match='Invalid atom:'):
        catpkgsplit2('invalid-atom')


def test_catpkgsplit2_wrong_tuple_size(mocker: MockerFixture) -> None:
    mock_catpkgsplit = mocker.patch('livecheck.utils.portage.catpkgsplit')
    mock_catpkgsplit.return_value = ('cat', 'pkg', '1.2.3')  # Only 3 elements
    catpkgsplit2.cache_clear()
    with pytest.raises(ValueError, match='Invalid atom:'):
        catpkgsplit2('cat/pkg-1.2.3')


def test_catpkgsplit2_category_none(mocker: MockerFixture) -> None:
    mock_catpkgsplit = mocker.patch('livecheck.utils.portage.catpkgsplit')
    mock_catpkgsplit.return_value = (None, 'pkg', '1.2.3', 'r0')
    catpkgsplit2.cache_clear()
    result = catpkgsplit2('pkg-1.2.3')
    assert result == (None, 'pkg', '1.2.3', 'r0')


@pytest.mark.parametrize(
    ('atom', 'cat', 'pkg', 'ebuild_version', 'revision', 'expected'),
    [
        # No revision or r0
        ('cat/pkg-1.2.3', 'cat', 'pkg', '1.2.3', 'r0', ('cat/pkg', 'cat', 'pkg', '1.2.3')),
        # With revision r1
        ('cat/pkg-1.2.3-r1', 'cat', 'pkg', '1.2.3', 'r1', ('cat/pkg', 'cat', 'pkg', '1.2.3-r1')),
        # With revision r2
        ('cat/pkg-2.0.0-r2', 'cat', 'pkg', '2.0.0', 'r2', ('cat/pkg', 'cat', 'pkg', '2.0.0-r2')),
        # No revision, just version
        ('cat/pkg-0.1', 'cat', 'pkg', '0.1', '', ('cat/pkg', 'cat', 'pkg', '0.1'))
    ])
def test_catpkg_catpkgsplit_variants(mocker: MockerFixture, atom: str, cat: str, pkg: str,
                                     ebuild_version: str, revision: str,
                                     expected: tuple[str, str, str, str]) -> None:
    mock_catpkgsplit2 = mocker.patch('livecheck.utils.portage.catpkgsplit2')
    mock_catpkgsplit2.return_value = (cat, pkg, ebuild_version, revision)
    catpkg_catpkgsplit.cache_clear()
    result = catpkg_catpkgsplit(atom)
    assert result == expected


def test_catpkg_catpkgsplit_category_none(mocker: MockerFixture) -> None:
    mock_catpkgsplit2 = mocker.patch('livecheck.utils.portage.catpkgsplit2')
    mock_catpkgsplit2.return_value = (None, 'pkg', '1.2.3', 'r0')
    catpkg_catpkgsplit.cache_clear()
    with pytest.raises(ValueError, match='Atom missing category'):
        catpkg_catpkgsplit('pkg-1.2.3')


def test_catpkg_catpkgsplit_revision_r0(mocker: MockerFixture) -> None:
    mock_catpkgsplit2 = mocker.patch('livecheck.utils.portage.catpkgsplit2')
    mock_catpkgsplit2.return_value = ('cat', 'pkg', '1.2.3', 'r0')
    catpkg_catpkgsplit.cache_clear()
    result = catpkg_catpkgsplit('cat/pkg-1.2.3')
    assert result == ('cat/pkg', 'cat', 'pkg', '1.2.3')


def test_catpkg_catpkgsplit_revision_non_r0(mocker: MockerFixture) -> None:
    mock_catpkgsplit2 = mocker.patch('livecheck.utils.portage.catpkgsplit2')
    mock_catpkgsplit2.return_value = ('cat', 'pkg', '1.2.3', 'r5')
    catpkg_catpkgsplit.cache_clear()
    result = catpkg_catpkgsplit('cat/pkg-1.2.3-r5')
    assert result == ('cat/pkg', 'cat', 'pkg', '1.2.3-r5')


@pytest.mark.parametrize(
    ('match', 'aux_get_return', 'expected'),
    [('cat/pkg-1.2.3', ['http://example.com/src.tar.gz mirror://gentoo/src.tar.gz'
                        ], 'http://example.com/src.tar.gz'),
     ('cat/pkg-1.2.3', ['mirror://gentoo/src.tar.gz ftp://example.com/src.tar.gz'
                        ], 'mirror://gentoo/src.tar.gz'),
     ('cat/pkg-1.2.3', ['ftp://example.com/src.tar.gz'], 'ftp://example.com/src.tar.gz'),
     ('cat/pkg-1.2.3', ['not_a_uri something_else'], ''), ('cat/pkg-1.2.3', [''], '')])
async def test_get_first_src_uri_basic(mocker: MockerFixture, match: str, aux_get_return: str,
                                       expected: str) -> None:
    mock_p = mocker.patch('livecheck.utils.portage.P')
    mock_p.async_aux_get = mocker.AsyncMock()
    mock_p.async_aux_get.return_value = aux_get_return
    result = await get_first_src_uri(match)
    assert result == expected


async def test_get_first_src_uri_with_search_dir(mocker: MockerFixture) -> None:
    mock_p = mocker.patch('livecheck.utils.portage.P')
    mock_p.async_aux_get = mocker.AsyncMock()
    mock_p.async_aux_get.return_value = ['https://example.com/foo.tar.gz']
    search_dir = Path('/some/dir')
    result = await get_first_src_uri('cat/pkg-1.2.3', search_dir)
    mock_p.async_aux_get.assert_called_with('cat/pkg-1.2.3', ['SRC_URI'], mytree=str(search_dir))
    assert result == 'https://example.com/foo.tar.gz'


async def test_get_first_src_uri_keyerror(mocker: MockerFixture) -> None:
    mock_p = mocker.patch('livecheck.utils.portage.P')
    mock_p.async_aux_get = mocker.AsyncMock()
    mock_p.async_aux_get.side_effect = KeyError('not found')
    result = await get_first_src_uri('cat/pkg-1.2.3')
    assert not result


async def test_get_first_src_uri_multiple_lines(mocker: MockerFixture) -> None:
    mock_p = mocker.patch('livecheck.utils.portage.P')
    # Simulate multiple lines, each line is split
    mock_p.async_aux_get = mocker.AsyncMock()
    mock_p.async_aux_get.return_value = [
        'not_a_uri', 'https://foo.com/bar.tar.gz', 'mirror://gentoo/baz.tar.gz'
    ]
    result = await get_first_src_uri('cat/pkg-1.2.3')
    assert result == 'https://foo.com/bar.tar.gz'


@pytest.mark.parametrize(
    ('aux_get_return', 'expected'),
    [(['https://a.example.com/src.tar.gz mirror://gentoo/src.tar.gz'],
      ('https://a.example.com/src.tar.gz', 'mirror://gentoo/src.tar.gz')),
     ([
         'https://a.example.com/src.tar.gz', 'not_a_uri https://a.example.com/src.tar.gz',
         'ftp://b.example.com/src.tar.gz'
     ], ('https://a.example.com/src.tar.gz', 'ftp://b.example.com/src.tar.gz')),
     (['mirror+https://github.com/o/r/archive/v1.tar.gz mirror://gentoo/src.tar.gz'],
      ('https://github.com/o/r/archive/v1.tar.gz', 'mirror://gentoo/src.tar.gz')),
     (['not_a_uri something_else'], ()), ([''], ())])
async def test_get_src_uris(mocker: MockerFixture, aux_get_return: list[str],
                            expected: tuple[str, ...]) -> None:
    mock_p = mocker.patch('livecheck.utils.portage.P')
    mock_p.async_aux_get = mocker.AsyncMock(return_value=aux_get_return)
    assert await get_src_uris('cat/pkg-1.2.3') == expected


async def test_get_src_uris_without_search_dir_uses_default_tree(mocker: MockerFixture) -> None:
    mock_p = mocker.patch('livecheck.utils.portage.P')
    mock_p.async_aux_get = mocker.AsyncMock(return_value=['https://example.com/foo.tar.gz'])
    assert await get_src_uris('cat/pkg-1.2.3') == ('https://example.com/foo.tar.gz',)
    mock_p.async_aux_get.assert_called_once_with('cat/pkg-1.2.3', ['SRC_URI'], mytree=None)


async def test_get_src_uris_keyerror(mocker: MockerFixture) -> None:
    mock_p = mocker.patch('livecheck.utils.portage.P')
    mock_p.async_aux_get = mocker.AsyncMock(side_effect=KeyError('not found'))
    assert await get_src_uris('cat/pkg-1.2.3') == ()


def test_get_repository_root_if_inside_inside_overlay(mocker: MockerFixture,
                                                      tmp_path: Path) -> None:
    # Setup fake repo structure
    repo_root = tmp_path / 'repo'
    repo_root.mkdir()
    subdir = repo_root / 'cat' / 'pkg'
    subdir.mkdir(parents=True)
    # Patch portage.config and settings
    mock_settings = {'PORTDIR_OVERLAY': str(repo_root), 'PORTDIR': str(tmp_path / 'main-repo')}
    mock_config = mocker.MagicMock()
    mock_config.__getitem__.side_effect = mock_settings.__getitem__
    mock_config.get.side_effect = mock_settings.get
    mocker.patch('livecheck.utils.portage.portage.config', return_value=mock_config)
    # Directory inside overlay
    result = get_repository_root_if_inside(subdir)
    assert result == (str(repo_root.resolve()), repo_root.name)


def test_get_repository_root_if_inside_inside_portdir(mocker: MockerFixture,
                                                      tmp_path: Path) -> None:
    portdir = tmp_path / 'main-repo'
    portdir.mkdir()
    subdir = portdir / 'foo'
    subdir.mkdir()
    mock_settings = {'PORTDIR_OVERLAY': str(tmp_path / 'overlay'), 'PORTDIR': str(portdir)}
    mock_config = mocker.MagicMock()
    mock_config.__getitem__.side_effect = mock_settings.__getitem__
    mock_config.get.side_effect = mock_settings.get
    mocker.patch('livecheck.utils.portage.portage.config', return_value=mock_config)
    result = get_repository_root_if_inside(subdir)
    assert result == (str(portdir.resolve()), portdir.name)


def test_get_repository_root_if_inside_not_in_any_repo(mocker: MockerFixture,
                                                       tmp_path: Path) -> None:
    overlay = tmp_path / 'overlay'
    overlay.mkdir()
    portdir = tmp_path / 'main-repo'
    portdir.mkdir()
    outside = tmp_path / 'outside'
    outside.mkdir()
    mock_settings = {'PORTDIR_OVERLAY': str(overlay), 'PORTDIR': str(portdir)}
    mock_config = mocker.MagicMock()
    mock_config.__getitem__.side_effect = mock_settings.__getitem__
    mock_config.get.side_effect = mock_settings.get
    mocker.patch('livecheck.utils.portage.portage.config', return_value=mock_config)
    result = get_repository_root_if_inside(outside)
    assert result == ('', '')


def test_get_repository_root_if_inside_local_path_exclusion(mocker: MockerFixture,
                                                            tmp_path: Path) -> None:
    overlay = tmp_path / 'overlay'
    overlay.mkdir()
    portdir = tmp_path / 'main-repo'
    portdir.mkdir()
    # Simulate a /local/ path
    local_dir = tmp_path / 'local' / 'repo'
    local_dir.mkdir(parents=True)
    mock_settings = {'PORTDIR_OVERLAY': str(overlay), 'PORTDIR': str(portdir)}
    mock_config = mocker.MagicMock()
    mock_config.__getitem__.side_effect = mock_settings.__getitem__
    mock_config.get.side_effect = mock_settings.get
    mocker.patch('livecheck.utils.portage.portage.config', return_value=mock_config)
    result = get_repository_root_if_inside(local_dir)
    assert result == ('', '')


@pytest.mark.parametrize(('version', 'expected'), [('1.2.3', False), ('1.2.3-alpha', True),
                                                   ('1.2.3-beta', True), ('1.2.3-pre', True),
                                                   ('1.2.3-dev', True), ('1.2.3-rc', True),
                                                   ('1.2.3-ALPHA', True), ('1.2.3-BETA', True),
                                                   ('1.2.3-PRE', True), ('1.2.3-DEV', True),
                                                   ('1.2.3-RC', True), ('1.2.3-final', False),
                                                   ('1.2.3-release', False), ('alpha', True),
                                                   ('beta', True), ('pre', True), ('dev', True),
                                                   ('rc', True), ('', False), ('1.2.3a', False),
                                                   ('1.2.3b', False), ('1.2.3rc1', True),
                                                   ('1.2.3dev1', True), ('1.2.3-pre1', True),
                                                   ('1.2.3alpha', True), ('1.2.3beta', True),
                                                   ('1.2.3rc', True), ('1.2.3dev', True),
                                                   ('1.2.3-rc2', True), ('1.2.3-dev2', True),
                                                   ('1.2.3-pre2', True)])
def test_is_version_development(
        version: str,
        expected: bool) -> None:  # ruff:ignore[boolean-annotated-positional-parameter]
    assert is_version_development(version) == expected


@pytest.mark.parametrize(('a', 'b', 'expected'),
                         [('foobar', 'foo', 'bar'), ('foo', 'foobar', ''), ('foobar', 'foobar', ''),
                          ('foobar', '', 'foobar'), ('', 'foobar', ''), ('abcde', 'abc', 'de'),
                          ('abc', 'abcde', ''), ('abc', 'abc', ''), ('abc', 'def', 'abc'),
                          ('prefix_rest', 'prefix_', 'rest'), ('prefix_rest', 'prefix', '_rest'),
                          ('prefix', 'prefix', ''), ('prefix', 'pre', 'fix'), ('', '', '')])
def test_remove_initial_match_various_cases(a: str, b: str, expected: str) -> None:
    assert remove_initial_match(a, b) == expected


@pytest.mark.parametrize(('old', 'new', 'vercmp_result', 'expected'), [('1.2.3', '1.2.4', -1, True),
                                                                       ('1.2.3', '1.2.3', 0, False),
                                                                       ('1.2.4', '1.2.3', 1, False),
                                                                       ('2.0', '2.1', -1, True),
                                                                       ('2.1', '2.0', 1, False),
                                                                       ('1.0', '1.0.0', -1, True),
                                                                       ('1.0.0', '1.0', 1, False)])
def test_compare_versions(
        mocker: MockerFixture, old: str, new: str, vercmp_result: int,
        expected: bool) -> None:  # ruff:ignore[boolean-annotated-positional-parameter]
    mock_vercmp = mocker.patch('livecheck.utils.portage.vercmp', return_value=vercmp_result)
    result = compare_versions(old, new)
    mock_vercmp.assert_called_once_with(old, new)
    assert result is expected


@pytest.mark.parametrize(('distdir_value', 'expected'),
                         [('/custom/distdir', Path('/custom/distdir')),
                          ('', Path('/var/cache/distfiles')), (None, Path('/var/cache/distfiles'))])
def test_get_distdir(mocker: MockerFixture, distdir_value: str | None, expected: Path) -> None:
    mock_settings = {'DISTDIR': distdir_value} if distdir_value is not None else {}
    mock_config = mocker.MagicMock()
    mock_config.get.side_effect = mock_settings.get
    mocker.patch('livecheck.utils.portage.portage.config', return_value=mock_config)
    result = get_distdir()
    assert result == expected


@pytest.mark.parametrize(('ebuild_path', 'doebuild_return', 'expected'),
                         [('/path/to/foo.ebuild', 0, True), ('/path/to/bar.ebuild', 1, False),
                          ('/path/to/baz.ebuild', -1, False)])
def test_fetch_ebuild_basic(
        mocker: MockerFixture, ebuild_path: str, doebuild_return: int,
        expected: bool) -> None:  # ruff:ignore[boolean-annotated-positional-parameter]
    mock_config = mocker.MagicMock()
    mock_portage = mocker.patch('livecheck.utils.portage.portage')
    mock_portage.config.return_value = mock_config
    mock_portage.doebuild.return_value = doebuild_return

    result = fetch_ebuild(ebuild_path)
    mock_portage.config.assert_called_once_with(clone=mock_portage.settings)
    mock_portage.doebuild.assert_called_once_with(ebuild_path,
                                                  'fetch',
                                                  settings=mock_config,
                                                  tree='porttree')
    assert result is expected


@pytest.mark.parametrize(('ebuild_path', 'doebuild_return', 'expected'),
                         [('/path/to/foo.ebuild', 0, True), ('/path/to/bar.ebuild', 1, False),
                          ('/path/to/baz.ebuild', -1, False)])
def test_digest_ebuild_basic(
        mocker: MockerFixture, ebuild_path: str, doebuild_return: int,
        expected: bool) -> None:  # ruff:ignore[boolean-annotated-positional-parameter]
    mock_config = mocker.MagicMock()
    mock_portage = mocker.patch('livecheck.utils.portage.portage')
    mock_portage.config.return_value = mock_config
    mock_portage.doebuild.return_value = doebuild_return

    result = digest_ebuild(ebuild_path)
    mock_portage.config.assert_called_once_with(clone=mock_portage.settings)
    mock_portage.doebuild.assert_called_once_with(ebuild_path,
                                                  'digest',
                                                  settings=mock_config,
                                                  tree='porttree')
    assert result is expected


def test_digest_ebuild_portage_exception(mocker: MockerFixture) -> None:
    mock_portage = mocker.patch('livecheck.utils.portage.portage')
    mock_portage.doebuild.side_effect = exception.CorruptionKeyError('cat/pkg-1.0')

    assert digest_ebuild('/path/to/foo.ebuild') is False


def test_digest_ebuild_quiets_fetch_commands(mocker: MockerFixture) -> None:
    commands = {
        'FETCHCOMMAND': 'wget -t 3 -O "${DISTDIR}/${FILE}" "${URI}"',
        'FETCHCOMMAND_RSYNC': 'rsync -LtvP "${URI}" "${DISTDIR}/${FILE}"',
        'PATH': '/usr/bin',
        'RESUMECOMMAND_HTTPS': '/usr/bin/curl -o "${DISTDIR}/${FILE}" "${URI}"'
    }
    mock_config = mocker.MagicMock()
    mock_config.__iter__.side_effect = lambda: iter(tuple(commands))
    mock_config.__getitem__.side_effect = commands.__getitem__
    mock_config.__setitem__.side_effect = commands.__setitem__
    mock_portage = mocker.patch('livecheck.utils.portage.portage')
    mock_portage.config.return_value = mock_config
    mock_portage.doebuild.return_value = 0

    assert digest_ebuild('/path/to/foo.ebuild') is True
    assert commands['FETCHCOMMAND'] == 'wget --no-verbose -t 3 -O "${DISTDIR}/${FILE}" "${URI}"'
    assert commands['RESUMECOMMAND_HTTPS'] == ('/usr/bin/curl --silent --show-error -o '
                                               '"${DISTDIR}/${FILE}" "${URI}"')
    assert commands['FETCHCOMMAND_RSYNC'] == 'rsync -LtvP "${URI}" "${DISTDIR}/${FILE}"'
    assert mock_config.backup_changes.call_count == 2
    mock_config.backup_changes.assert_has_calls(
        [mocker.call('FETCHCOMMAND'),
         mocker.call('RESUMECOMMAND_HTTPS')], any_order=True)


@pytest.mark.parametrize(
    ('clean_return', 'unpack_return', 'workdir_exists', 'workdir_is_dir', 'expected'),
    [
        # clean fails
        (1, 0, True, True, ''),
        # unpack fails
        (0, 1, True, True, ''),
        # workdir does not exist
        (0, 0, False, True, ''),
        # workdir exists but is not a dir
        (0, 0, True, False, ''),
        # workdir exists and is a dir
        (0, 0, True, True, '/some/workdir')
    ])
def test_unpack_ebuild(
        mocker: MockerFixture,
        clean_return: int,
        unpack_return: int,
        workdir_exists: bool,  # ruff:ignore[boolean-annotated-positional-parameter]
        workdir_is_dir: bool,  # ruff:ignore[boolean-annotated-positional-parameter]
        expected: str) -> None:
    mock_config = mocker.MagicMock()
    mock_portage = mocker.patch('livecheck.utils.portage.portage')
    mock_portage.config.return_value = mock_config
    mock_portage.doebuild.side_effect = [clean_return, unpack_return]
    mock_config.__getitem__.return_value = '/some/workdir'

    mock_path = mocker.patch('livecheck.utils.portage.Path')
    mock_workdir = mock_path.return_value
    mock_workdir.exists.return_value = workdir_exists
    mock_workdir.is_dir.return_value = workdir_is_dir
    mock_workdir.__str__.return_value = '/some/workdir'

    result = unpack_ebuild('/path/to/foo.ebuild')

    assert result == expected
    mock_portage.config.assert_called_once_with(clone=mock_portage.settings)
    # Only call doebuild for clean and unpack if clean succeeds
    if clean_return != 0:
        assert mock_portage.doebuild.call_count == 1
        mock_portage.doebuild.assert_any_call('/path/to/foo.ebuild',
                                              'clean',
                                              settings=mock_config,
                                              tree='porttree')
    else:
        assert mock_portage.doebuild.call_count == 2
        mock_portage.doebuild.assert_any_call('/path/to/foo.ebuild',
                                              'clean',
                                              settings=mock_config,
                                              tree='porttree')
        mock_portage.doebuild.assert_any_call('/path/to/foo.ebuild',
                                              'unpack',
                                              settings=mock_config,
                                              tree='porttree')
    if clean_return == 0 and unpack_return == 0:
        mock_path.assert_called_with('/some/workdir')
        mock_workdir.exists.assert_called_once()
    else:
        mock_path.assert_not_called()


@pytest.mark.parametrize(
    ('results', 'repo', 'ebuild', 'settings_attrs', 'expected_version'),
    [
        # Basic: transformation and regex not set, sanitize_version used, valid version
        ([{
            'tag': '1.2.4'
        }, {
            'tag': '1.2.3'
        }], 'repo', 'cat/pkg-1.2.3', {
            'transformations': {},
            'regex_version': {},
            'restrict_version_process': '',
            'restrict_version': {},
            'stable_version': {},
            'is_devel': lambda _: False
        }, '1.2.4'),
        # Transformation function present
        ([{
            'tag': 'v1.2.5'
        }, {
            'tag': 'v1.2.4'
        }], 'repo', 'cat/pkg-1.2.3', {
            'transformations': {
                'cat/pkg': lambda tag: tag.lstrip('v')
            },
            'regex_version': {},
            'restrict_version_process': '',
            'restrict_version': {},
            'stable_version': {},
            'is_devel': lambda _: False
        }, '1.2.5'),
        # Regex version present
        ([{
            'tag': 'foo-1.2.6'
        }, {
            'tag': 'foo-1.2.5'
        }], 'repo', 'cat/pkg-1.2.3', {
            'transformations': {},
            'regex_version': {
                'cat/pkg': (r'foo-', '')
            },
            'restrict_version_process': '',
            'restrict_version': {},
            'stable_version': {},
            'is_devel': lambda _: False
        }, '1.2.6'),
        # Version filtered out by restrict_version_process
        (
            [{
                'tag': '1.2.7'
            }, {
                'tag': '1.2.8'
            }],
            'repo',
            'cat/pkg-1.2.3',
            {
                'transformations': {},
                'regex_version': {},
                'restrict_version_process': '2.8',  # No version startswith 2.8
                'restrict_version': {},
                'stable_version': {},
                'is_devel': lambda _: False
            },
            None),
        # Version filtered out by catpkg_catpkgsplit ValueError
        ([{
            'tag': 'bad_ver'
        }], 'repo', 'cat/pkg-1.2.3', {
            'transformations': {},
            'regex_version': {},
            'restrict_version_process': '',
            'restrict_version': {},
            'stable_version': {},
            'is_devel': lambda _: False
        }, None),
        # Accept version returns False
        ([{
            'tag': '1.2.9'
        }], 'repo', 'cat/pkg-1.2.3', {
            'transformations': {},
            'regex_version': {},
            'restrict_version_process': '',
            'restrict_version': {},
            'stable_version': {},
            'is_devel': lambda _: False,
            'accept_version': False
        }, None),
        # Ebuild version has more than one dot, but tag version has none (should skip)
        ([{
            'tag': 'foo'
        }], 'repo', 'cat/pkg-1.2.3.4', {
            'transformations': {},
            'regex_version': {},
            'restrict_version_process': '',
            'restrict_version': {},
            'stable_version': {},
            'is_devel': lambda _: False
        }, None)
    ])
def test_get_last_version_cases(mocker: MockerFixture, results: Collection[Mapping[str, str]],
                                repo: str, ebuild: str, settings_attrs: Mapping[str, Any],
                                expected_version: str | None) -> None:
    # Patch catpkg_catpkgsplit to handle ebuild and tag versions
    def fake_catpkg_catpkgsplit(atom: str) -> tuple[str, str, str, str]:
        if atom == ebuild:
            return ('cat/pkg', 'cat', 'pkg', '1.2.3')
        if atom.startswith('cat/pkg-'):
            version = atom.split('-', 1)[1]
            if version == 'bad_ver':
                msg = 'bad version'
                raise ValueError(msg)
            return ('cat/pkg', 'cat', 'pkg', version)
        msg = 'bad atom'
        raise ValueError(msg)

    mocker.patch('livecheck.utils.portage.catpkg_catpkgsplit', side_effect=fake_catpkg_catpkgsplit)
    mocker.patch('livecheck.utils.portage.sanitize_version', side_effect=lambda v, _repo='': v)
    mocker.patch('livecheck.utils.portage.compare_versions', side_effect=operator.lt)

    # Patch accept_version if requested
    if settings_attrs.get('accept_version', True) is False:
        mocker.patch('livecheck.utils.portage.accept_version', return_value=False)
    else:
        mocker.patch('livecheck.utils.portage.accept_version', return_value=True)

    # Build dummy settings
    dummy_settings = mocker.Mock()
    for k, v in settings_attrs.items():
        setattr(dummy_settings, k, v)

    result = get_last_version(results, repo, ebuild, dummy_settings)
    if expected_version is None:
        assert result == {}
    else:
        assert result['version'] == expected_version


def test_get_last_version_sanitize_version_returns_empty(mocker: MockerFixture) -> None:
    # Patch catpkg_catpkgsplit to handle ebuild and tag versions
    def fake_catpkg_catpkgsplit(atom: str) -> tuple[str, str, str, str]:
        if atom == 'cat/pkg-1.2.3':
            return ('cat/pkg', 'cat', 'pkg', '1.2.3')
        msg = 'bad atom'
        raise ValueError(msg)

    mocker.patch('livecheck.utils.portage.catpkg_catpkgsplit', side_effect=fake_catpkg_catpkgsplit)
    mocker.patch('livecheck.utils.portage.sanitize_version', return_value='')

    results = [{'tag': '1.2.3'}]
    repo = 'repo'
    ebuild = 'cat/pkg-1.2.3'
    dummy_settings = mocker.Mock()
    dummy_settings.transformations = {}
    dummy_settings.regex_version = {}
    dummy_settings.restrict_version_process = ''
    dummy_settings.restrict_version = {}
    dummy_settings.stable_version = {}
    dummy_settings.is_devel = lambda _: False

    result = get_last_version(results, repo, ebuild, dummy_settings)
    assert result == {}


def test_get_last_version_catpkg_catpkgsplit_raises_value_error(mocker: MockerFixture) -> None:
    # Patch catpkg_catpkgsplit to raise ValueError
    mocker.patch('livecheck.utils.portage.catpkg_catpkgsplit',
                 side_effect=[('cat/pkg', 'cat', 'pkg', '1.2.3'),
                              ValueError('bad atom')])

    results = [{'tag': '1.2.3'}]
    repo = 'repo'
    ebuild = 'cat/pkg-1.2.3'
    dummy_settings = mocker.Mock()
    dummy_settings.transformations = {}
    dummy_settings.regex_version = {}
    dummy_settings.restrict_version_process = ''
    dummy_settings.restrict_version = {}
    dummy_settings.stable_version = {}
    dummy_settings.is_devel = lambda _: False

    result = get_last_version(results, repo, ebuild, dummy_settings)
    assert result == {}


def test_get_last_version_rejects_mismatched_version_reference(mocker: MockerFixture) -> None:
    dummy_settings = mocker.Mock()
    dummy_settings.regex_version = {}
    dummy_settings.restrict_version = {}
    dummy_settings.restrict_version_process = ''
    dummy_settings.stable_version = {}
    dummy_settings.transformations = {}
    dummy_settings.is_devel = lambda _: False

    result = get_last_version([{
        'tag': 'helm-loki-7.0.0'
    }, {
        'tag': 'v3.7.2'
    }],
                              'loki',
                              'app-metrics/loki-3.7.1',
                              dummy_settings,
                              version_reference='v3.7.1')

    assert result['version'] == '3.7.2'
    assert result['tag'] == 'v3.7.2'


def test_get_last_version_regex_version_beats_version_reference(mocker: MockerFixture) -> None:
    dummy_settings = mocker.Mock()
    dummy_settings.regex_version = {'dev-util/ghidra-xbe': (r'^(?:build-)?(\d{8})\d{4}$', r'0_p\1')}
    dummy_settings.restrict_version = {}
    dummy_settings.restrict_version_process = ''
    dummy_settings.stable_version = {}
    dummy_settings.transformations = {}
    dummy_settings.is_devel = lambda _: False

    result = get_last_version([{
        'tag': 'build-202602250354'
    }, {
        'tag': 'build-202509032227'
    }],
                              'ghidra-xbe',
                              'dev-util/ghidra-xbe-0_p20260225',
                              dummy_settings,
                              version_reference='build-202602250354')

    # Without the rewrite the reference strips the `build-` prefix and yields `202602250354`.
    assert result['version'] == '0_p20260225'


def test_get_last_version_version_reference_without_ebuild_version(mocker: MockerFixture) -> None:
    dummy_settings = mocker.Mock()
    dummy_settings.regex_version = {}
    dummy_settings.restrict_version = {}
    dummy_settings.restrict_version_process = ''
    dummy_settings.stable_version = {}
    dummy_settings.transformations = {}
    dummy_settings.is_devel = lambda _: False

    result = get_last_version([{
        'tag': 'v3.7.2'
    }],
                              'loki',
                              'app-metrics/loki-3.7.1',
                              dummy_settings,
                              version_reference='unrelated-reference')

    assert result['version'] == '3.7.2'
    assert result['tag'] == 'v3.7.2'


def test_get_last_version_renamed_version_uses_reference_prefix(mocker: MockerFixture) -> None:
    dummy_settings = mocker.Mock()
    dummy_settings.regex_version = {}
    dummy_settings.restrict_version = {}
    dummy_settings.restrict_version_process = ''
    dummy_settings.stable_version = {}
    dummy_settings.transformations = {}
    dummy_settings.is_devel = lambda _: False

    # The ebuild version is absent from the reference because the ebuild renames it, so only the
    # `dosbox-x-v` prefix identifies a release tag.
    result = get_last_version([{
        'tag': 'dosbox-x-wip-20180715-1600'
    }, {
        'tag': 'dosbox-x-v2026.07.02'
    }],
                              'dosbox-x',
                              'games-emulation/dosbox-x-2026.3.29',
                              dummy_settings,
                              version_reference='dosbox-x-v2025.10.07')

    assert result['version'] == '2026.7.2'
    assert result['tag'] == 'dosbox-x-v2026.07.02'


def test_get_last_version_renamed_version_ignores_bare_v_prefix(mocker: MockerFixture) -> None:
    dummy_settings = mocker.Mock()
    dummy_settings.regex_version = {}
    dummy_settings.restrict_version = {}
    dummy_settings.restrict_version_process = ''
    dummy_settings.stable_version = {}
    dummy_settings.transformations = {}
    dummy_settings.is_devel = lambda _: False

    # A `v` marker says nothing about the tag scheme, so a tag using a longer scheme still counts.
    result = get_last_version([{
        'tag': 'underthesea-v9.5.0'
    }, {
        'tag': 'v9.3.0'
    }],
                              'underthesea',
                              'dev-python/underthesea-core-9.4.0',
                              dummy_settings,
                              version_reference='v8.3.0')

    assert result['version'] == '9.5.0'
    assert result['tag'] == 'underthesea-v9.5.0'


def test_get_last_version_rejects_mismatched_file_reference(mocker: MockerFixture) -> None:
    dummy_settings = mocker.Mock()
    dummy_settings.regex_version = {}
    dummy_settings.restrict_version = {}
    dummy_settings.restrict_version_process = ''
    dummy_settings.stable_version = {}
    dummy_settings.transformations = {}
    dummy_settings.is_devel = lambda _: False

    result = get_last_version([{
        'tag': 'helm-loki-7.0.0.x86_64.rpm',
        'url': 'https://example.com/helm-loki-7.0.0.x86_64.rpm'
    }, {
        'tag': 'loki-3.7.2.x86_64.rpm',
        'url': 'https://example.com/loki-3.7.2.x86_64.rpm'
    }],
                              'loki',
                              'app-admin/loki-3.7.1',
                              dummy_settings,
                              version_reference='loki-3.7.1.x86_64.rpm')

    assert result['version'] == '3.7.2'
    assert result['tag'] == 'loki-3.7.2.x86_64.rpm'


def test_get_last_version_infers_reference_from_packaged_tag(mocker: MockerFixture) -> None:
    dummy_settings = mocker.Mock()
    dummy_settings.regex_version = {}
    dummy_settings.restrict_version = {}
    dummy_settings.restrict_version_process = ''
    dummy_settings.stable_version = {}
    dummy_settings.transformations = {}
    dummy_settings.is_devel = lambda _: False

    # Without a reference, the tag naming the packaged version identifies the release scheme, so
    # the dated `weekly.*` tags are not mistaken for a release.
    result = get_last_version([{
        'tag': 'weekly.2012-03-27'
    }, {
        'tag': 'go1.27.2'
    }, {
        'tag': 'go1.27.1'
    }], 'go', 'dev-lang/go-1.27.1', dummy_settings)

    assert result['version'] == '1.27.2'
    assert result['tag'] == 'go1.27.2'


def test_get_last_version_does_not_infer_reference_with_transformation(
        mocker: MockerFixture) -> None:
    dummy_settings = mocker.Mock()
    dummy_settings.regex_version = {}
    dummy_settings.restrict_version = {}
    dummy_settings.restrict_version_process = ''
    dummy_settings.stable_version = {}
    dummy_settings.transformations = {'dev-lang/go': lambda tag: tag.removeprefix('go')}
    dummy_settings.is_devel = lambda _: False

    result = get_last_version([{
        'tag': 'weekly.2012-03-27'
    }, {
        'tag': 'go1.27.1'
    }], 'go', 'dev-lang/go-1.27.1', dummy_settings)

    assert result['version'] == '2012.3.27'
    assert result['tag'] == 'weekly.2012-03-27'


@pytest.mark.parametrize(('development', 'expected'), [(False, '2.6.0'),
                                                       (True, '2.6.1_pre202611023')])
def test_get_last_version_treats_canary_as_development(
        mocker: MockerFixture,
        development: bool,  # ruff:ignore[boolean-annotated-positional-parameter]
        expected: str) -> None:
    dummy_settings = mocker.Mock()
    dummy_settings.regex_version = {}
    dummy_settings.restrict_version = {}
    dummy_settings.restrict_version_process = ''
    dummy_settings.stable_version = {}
    dummy_settings.transformations = {}
    dummy_settings.is_devel = lambda _: development

    result = get_last_version([{
        'tag': '2.5.3'
    }, {
        'tag': '2.6.0'
    }, {
        'tag': '2.6.1-canary.20261102.3'
    }], '', 'cat/pkg-2.5.3', dummy_settings)

    assert result['version'] == expected


@pytest.mark.parametrize(('results', 'ebuild', 'expected'), [
    ([{
        'tag': 'v1.2.4'
    }, {
        'tag': 'v1.2.3'
    }], 'cat/pkg-1.2.3-r2', {
        'tag': 'v1.2.3'
    }),
    ([{
        'tag': 'v1.2.4'
    }], 'cat/pkg-1.2.3', None),
])
def test_current_version_result(mocker: MockerFixture, results: Collection[Mapping[str, str]],
                                ebuild: str, expected: Mapping[str, str] | None) -> None:
    dummy_settings = mocker.Mock()
    dummy_settings.regex_version = {}
    dummy_settings.transformations = {}

    assert current_version_result(results, 'pkg', ebuild, dummy_settings) == expected


@pytest.mark.parametrize(
    ('ebuild_version', 'version', 'catpkg', 'settings_attrs', 'expected'),
    [
        # ebuild_version is development, should return True
        ('1.2.3-alpha', '1.2.4', 'cat/pkg', {
            'stable_version': {},
            'is_devel': lambda _: False
        }, True),
        # settings.is_devel returns True, should return True
        ('1.2.3', '1.2.4', 'cat/pkg', {
            'stable_version': {},
            'is_devel': lambda _: True
        }, True),
        # stable_version regex matches version, should return True
        ('1.2.3', '2.0.0', 'cat/pkg', {
            'stable_version': {
                'cat/pkg': r'^2\..*'
            },
            'is_devel': lambda _: False
        }, True),
        # version is development, should return False
        ('1.2.3', '1.2.4-beta', 'cat/pkg', {
            'stable_version': {},
            'is_devel': lambda _: False
        }, False),
        # stable_version regex does not match version, should return False
        ('1.2.3', '3.0.0', 'cat/pkg', {
            'stable_version': {
                'cat/pkg': r'^2\..*'
            },
            'is_devel': lambda _: False
        }, False),
        # Neither development nor stable, should return True
        ('1.2.3', '1.2.4', 'cat/pkg', {
            'stable_version': {},
            'is_devel': lambda _: False
        }, True),
        # Both ebuild_version and version are not development, but stable_version is set and matches
        ('1.2.3', '2.1.0', 'cat/pkg', {
            'stable_version': {
                'cat/pkg': r'^2\..*'
            },
            'is_devel': lambda _: False
        }, True),
        # Both ebuild_version and version are not development, but stable_version is set and does
        # not match.
        ('1.2.3', '3.1.0', 'cat/pkg', {
            'stable_version': {
                'cat/pkg': r'^2\..*'
            },
            'is_devel': lambda _: False
        }, False)
    ])
def test_accept_version_cases(
        mocker: MockerFixture, ebuild_version: str, version: str, catpkg: str,
        settings_attrs: Mapping[str, Any],
        expected: bool) -> None:  # ruff:ignore[boolean-annotated-positional-parameter]
    # Patch is_version_development to match the real implementation
    mocker.patch(
        'livecheck.utils.portage.is_version_development',
        side_effect=lambda v: 'alpha' in v or 'beta' in v or 'dev' in v or 'rc' in v or 'pre' in v)
    # Patch re.match to use the real re.match
    mocker.patch('livecheck.utils.portage.re', real_re)
    # Build dummy settings
    dummy_settings = mocker.Mock()
    for k, v in settings_attrs.items():
        setattr(dummy_settings, k, v)
    result = accept_version(ebuild_version, version, catpkg, dummy_settings)
    assert result is expected


async def test_get_aux_calls_async_aux_get(mocker: MockerFixture) -> None:
    mock_p = mocker.patch('livecheck.utils.portage.P')
    mock_p.async_aux_get = mocker.AsyncMock(return_value=['https://example.com/src.tar.gz'])
    result = await get_aux('cat/pkg-1.2.3', ['SRC_URI'], mytree='/repo')
    assert result == ['https://example.com/src.tar.gz']
    mock_p.async_aux_get.assert_awaited_once_with('cat/pkg-1.2.3', ['SRC_URI'], mytree='/repo')


async def test_get_fetch_map_calls_async_fetch_map(mocker: MockerFixture) -> None:
    mock_p = mocker.patch('livecheck.utils.portage.P')
    mock_p.async_fetch_map = mocker.AsyncMock(return_value={'src.tar.gz': ('uri',)})
    result = await get_fetch_map('cat/pkg-1.2.3')
    assert result == {'src.tar.gz': ('uri',)}
    mock_p.async_fetch_map.assert_awaited_once_with('cat/pkg-1.2.3')


@pytest.mark.parametrize(('search_subdirectory', 'expected'),
                         [('', ['cat1/pkg1', 'cat1/pkg2', 'cat2/pkg3']),
                          ('cat1', ['cat1/pkg1', 'cat1/pkg2']), ('cat1/pkg2', ['cat1/pkg2']),
                          ('cat1/pkg2/files', ['cat1/pkg2']), ('.stray-directory', []),
                          ('metadata', [])])
def test_get_repository_catpkgs(mocker: MockerFixture, tmp_path: Path, search_subdirectory: str,
                                expected: list[str]) -> None:
    mock_p = mocker.patch('livecheck.utils.portage.P')
    mock_p.settings.categories = frozenset({'cat1', 'cat2'})
    mock_p.cp_all.return_value = ['cat1/pkg1', 'cat1/pkg2', 'cat2/pkg3']
    search_dir = tmp_path / search_subdirectory
    search_dir.mkdir(parents=True, exist_ok=True)
    assert get_repository_catpkgs(search_dir, tmp_path) == expected
    mock_p.cp_all.assert_called_once_with(trees=[str(tmp_path)])


def test_get_repository_catpkgs_outside_repository(mocker: MockerFixture, tmp_path: Path) -> None:
    mock_p = mocker.patch('livecheck.utils.portage.P')
    mock_p.settings.categories = frozenset({'cat1'})
    mock_p.cp_all.return_value = ['cat1/pkg1']
    outside = tmp_path / 'outside'
    repo_root = tmp_path / 'repo'
    outside.mkdir()
    repo_root.mkdir()
    assert get_repository_catpkgs(outside, repo_root) == ['cat1/pkg1']


def test_get_repository_catpkgs_warns_about_unknown_category(mocker: MockerFixture,
                                                             tmp_path: Path) -> None:
    mock_p = mocker.patch('livecheck.utils.portage.P')
    mock_log = mocker.patch('livecheck.utils.portage.log')
    mock_p.settings.categories = frozenset({'cat1'})
    mock_p.cp_all.return_value = ['cat1/pkg1']
    (tmp_path / 'cat1' / 'pkg1').mkdir(parents=True)
    (tmp_path / 'cat1' / 'pkg1' / 'pkg1-1.0.ebuild').touch()
    (tmp_path / 'not-a-category' / 'pkg2').mkdir(parents=True)
    (tmp_path / 'not-a-category' / 'pkg2' / 'pkg2-1.0.ebuild').touch()
    (tmp_path / '.stray-directory').mkdir()
    (tmp_path / '.stray-directory' / 'generated.ebuild').touch()
    (tmp_path / 'metadata').mkdir()
    assert get_repository_catpkgs(tmp_path, tmp_path) == ['cat1/pkg1']
    assert mock_log.warning.call_count == 1
    assert mock_log.warning.call_args.args[1] == 'not-a-category'
