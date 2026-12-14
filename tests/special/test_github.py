from __future__ import annotations

from http import HTTPStatus
from typing import TYPE_CHECKING, Any

import pytest

from livecheck.settings_model import LivecheckSettings
from livecheck.special.github import (
    extract_owner_repo,
    get_branch,
    get_github_branch_for_commit,
    get_latest_github,
    get_latest_github_commit,
    get_latest_github_commit2,
    get_latest_github_metadata,
    get_latest_github_package,
    is_github,
)

if TYPE_CHECKING:
    from collections.abc import Collection, Mapping
    from unittest.mock import Mock

    from pytest_mock import MockerFixture

    from tests.conftest import NiquestsMocker

test_cases = {
    'test_extract_owner_repo_valid_github_com': {
        'url': 'https://github.com/username/repo',
        'expected': ('https://github.com/username/repo', 'username', 'repo'),
        'is_github': True
    },
    'test_extract_owner_repo_valid_github_io': {
        'url': 'https://username.github.io/repo',
        'expected': ('https://username.github.io/repo', 'username', 'repo'),
        'is_github': True
    },
    'test_extract_owner_repo_invalid_url': {
        'url': 'https://example.com/username/repo',
        'expected': ('', '', ''),
        'is_github': False
    },
    'test_extract_owner_repo_no_repo': {
        'url': 'https://github.com/username/',
        'expected': ('', '', ''),
        'is_github': False
    },
    'test_extract_owner_repo_empty_string': {
        'url': '',
        'expected': ('', '', ''),
        'is_github': False
    },
    'test_extract_owner_repo_github_com_with_dot_git': {
        'url': 'https://github.io/username/repo.git',
        'expected': ('https://github.io/username/repo', 'username', 'repo'),
        'is_github': True
    },
    'test_extract_owner_repo_github_com_with_subpath': {
        'url': 'https://github.com/username/repo/subpath',
        'expected': ('https://github.com/username/repo', 'username', 'repo'),
        'is_github': True
    },
    'test_extract_owner_repo_github_com_with_query_params': {
        'url': 'https://github.com/username/repo?param=value',
        'expected': ('https://github.com/username/repo', 'username', 'repo'),
        'is_github': True
    },
    'test_extract_owner_repo_github_com_with_fragment': {
        'url': 'https://github.com/username/repo#section',
        'expected': ('https://github.com/username/repo', 'username', 'repo'),
        'is_github': True
    },
    'test_extract_owner_repo_invalid_url2': {
        'url': 'https://github.org/username/repo.git',
        'expected': ('', '', ''),
        'is_github': False
    },
    'test_extract_owner_repo_invalid_url3': {
        'url': 'https://github.com',
        'expected': ('', '', ''),
        'is_github': False
    },
    'test_extract_owner_repo_invalid_url4': {
        'url': 'https://x.github.com',
        'expected': ('', '', ''),
        'is_github': False
    },
    'www-apps/icingaweb2': {
        'url': 'https://codeload.github.com/Icinga/icingaweb2/tar.gz/v2.9.0',
        'expected': ('https://codeload.github.com/Icinga', 'codeload', 'Icinga'),
        'is_github': True
    },
    'net-libs/neon': {
        'url': 'https://notroj.github.io/neon/neon-0.33.0.tar.gz',
        'expected': ('https://notroj.github.io/neon', 'notroj', 'neon'),
        'is_github': True
    }
}


@pytest.mark.parametrize('test_case', test_cases.values(), ids=test_cases.keys())
def test_extract_owner_repo(test_case: dict[str, Any]) -> None:
    assert extract_owner_repo(test_case['url']) == test_case['expected']


@pytest.mark.parametrize('test_case', test_cases.values(), ids=test_cases.keys())
def test_is_github(test_case: dict[str, Any]) -> None:
    assert is_github(test_case['url']) == test_case['is_github']


@pytest.mark.parametrize(
    ('url', 'ebuild', 'owner', 'repo', 'tag', 'sha', 'expected_version', 'expected_sha'),
    [
        ('https://github.com/username/repo', 'category/repo-1.0.0.ebuild', 'username', 'repo',
         'v1.0.0', 'deadbeef1234567890', '1.0.0', 'deadbeef1234567890'),
        ('https://github.com/username/repo', 'category/repo-2.0.0.ebuild', 'username', 'repo', '',
         '', '', ''),
        (
            'https://github.com/username/repo',
            'category/repo-1.0.0.ebuild',
            '',  # owner
            '',  # repo
            '',
            '',
            '',
            '')
    ])
@pytest.mark.asyncio
async def test_get_latest_github_package(mocker: MockerFixture, url: str, ebuild: str, owner: str,
                                         repo: str, tag: str, sha: str, expected_version: str,
                                         expected_sha: str) -> None:
    # Patch extract_owner_repo to control owner/repo/domain extraction
    mocker.patch(
        'livecheck.special.github.extract_owner_repo',
        return_value=(f'https://github.com/{owner}/{repo}' if owner and repo else '', owner, repo))

    # Patch get_content for the tags API and tag sha requests
    mock_get_content = mocker.patch('livecheck.special.github.get_content')
    # Patch get_last_version to simulate version extraction
    mock_get_last_version = mocker.patch('livecheck.special.github.get_last_version')

    if owner and repo and tag:
        # Simulate tags API JSON response, including entries that must be skipped
        mock_response_tags = mocker.Mock()
        mock_response_tags.json.return_value = [{'name': tag}, {'name': ''}, {}, 'junk']
        # Simulate tag sha API response
        mock_response_sha = mocker.Mock()
        mock_response_sha.json.return_value = {'object': {'sha': sha}}
        # get_content returns the tags response first, then the sha response
        mock_get_content.side_effect = [mock_response_tags, mock_response_sha]
        # get_last_version returns a dict with version and id
        mock_get_last_version.return_value = {'version': expected_version, 'id': tag}
    elif owner and repo and not tag:
        # Simulate a tags API JSON response with no entries
        mock_response_tags = mocker.Mock()
        mock_response_tags.json.return_value = []
        mock_get_content.return_value = mock_response_tags
        mock_get_last_version.return_value = None

    result = await get_latest_github_package(url, ebuild, mocker.Mock(branches={}))
    assert result == (expected_version, expected_sha)


@pytest.mark.asyncio
async def test_get_latest_github_package_no_response(mocker: MockerFixture) -> None:
    mocker.patch('livecheck.special.github.get_content', return_value=None)
    mocker.patch('livecheck.special.github.extract_owner_repo',
                 return_value=('domain', 'owner', 'repo'))
    result = await get_latest_github_package('', 'category/repo-1.0.0.ebuild',
                                             mocker.Mock(branches={}))
    assert result == ('', '')


@pytest.mark.asyncio
async def test_get_latest_github_package_invalid_json(mocker: MockerFixture) -> None:
    # Patch extract_owner_repo to return valid values
    mocker.patch('livecheck.special.github.extract_owner_repo',
                 return_value=('https://github.com/owner/repo', 'owner', 'repo'))
    # Patch get_content to return a response whose body is not valid JSON
    mock_response = mocker.Mock()
    mock_response.json.side_effect = ValueError
    mocker.patch('livecheck.special.github.get_content', return_value=mock_response)
    result = await get_latest_github_package('https://github.com/owner/repo',
                                             'cat/repo-1.0.0.ebuild', mocker.Mock())
    assert result == ('', '')


@pytest.mark.asyncio
async def test_get_latest_github_package_non_list_json(mocker: MockerFixture) -> None:
    mocker.patch('livecheck.special.github.extract_owner_repo',
                 return_value=('https://github.com/owner/repo', 'owner', 'repo'))
    # Simulate an API error object instead of a list of tags
    mock_response = mocker.Mock()
    mock_response.json.return_value = {'message': 'Not Found'}
    mocker.patch('livecheck.special.github.get_content', return_value=mock_response)
    result = await get_latest_github_package('https://github.com/owner/repo',
                                             'cat/repo-1.0.0.ebuild', mocker.Mock())
    assert result == ('', '')


@pytest.mark.asyncio
async def test_get_latest_github_package_no_response_2(mocker: MockerFixture) -> None:
    tags_response = mocker.Mock()
    tags_response.json.return_value = [{'name': 'id'}]
    mocker.patch('livecheck.special.github.get_content', side_effect=[tags_response, None])
    mocker.patch('livecheck.special.github.extract_owner_repo',
                 return_value=('domain', 'owner', 'repo'))
    mocker.patch('livecheck.special.github.get_last_version',
                 return_value={
                     'version': 'version',
                     'id': 'id'
                 })
    result = await get_latest_github_package('', 'category/repo-1.0.0.ebuild',
                                             mocker.Mock(branches={}))
    assert result == ('version', '')


@pytest.mark.asyncio
async def test_get_github_branch_for_commit_uses_version_series(mocker: MockerFixture) -> None:
    mocker.patch('livecheck.special.github.extract_owner_repo',
                 return_value=('https://github.com/composer/composer', 'composer', 'composer'))
    ahead_response = mocker.Mock()
    ahead_response.json.return_value = {'status': 'ahead'}
    mocker.patch('livecheck.special.github.get_content', return_value=ahead_response)

    result = await get_github_branch_for_commit('https://github.com/composer/composer/releases',
                                                '2.9.8', '39ee8baff8e97a1b657bbfcd6a236ff93a5efbb2')

    assert result == '2.9'


@pytest.mark.asyncio
async def test_get_github_branch_for_commit_two_part_version(mocker: MockerFixture) -> None:
    mocker.patch('livecheck.special.github.extract_owner_repo',
                 return_value=('https://github.com/org/repo', 'org', 'repo'))
    ahead_response = mocker.Mock()
    ahead_response.json.return_value = {'status': 'identical'}
    mocker.patch('livecheck.special.github.get_content', return_value=ahead_response)

    result = await get_github_branch_for_commit('https://github.com/org/repo/releases', '10.4',
                                                'c' * 40)

    assert result == '10.4'


@pytest.mark.asyncio
async def test_get_latest_github_package_uses_release_download_tag(
        mocker: MockerFixture, requests_mock: NiquestsMocker) -> None:
    tags_response = mocker.Mock()
    tags_response.json.return_value = [{'name': 'helm-loki-7.0.0'}, {'name': 'v3.7.2'}]
    mocker.patch('livecheck.special.github.extract_owner_repo',
                 return_value=('https://github.com/grafana/loki', 'grafana', 'loki'))
    mocker.patch('livecheck.special.github.get_content', side_effect=[tags_response, None])
    mocker.patch('livecheck.utils.requests.get_api_credentials', return_value=None)
    requests_mock.get('https://api.github.com/repos/grafana/loki/releases/tags/v3.7.2',
                      json={'prerelease': False},
                      status_code=HTTPStatus.OK)
    settings = mocker.Mock()
    settings.regex_version = {}
    settings.restrict_version = {}
    settings.restrict_version_process = ''
    settings.stable_version = {}
    settings.transformations = {}
    settings.is_devel = lambda _: False

    result = await get_latest_github_package(
        'https://github.com/grafana/loki/releases/download/v3.7.1/loki-3.7.1.x86_64.rpm',
        'app-metrics/loki-3.7.1', settings)

    assert result == ('3.7.2', '')


@pytest.mark.parametrize(
    ('published', 'development', 'expected'),
    [
        # Grafana Alloy pushed the `v1.22.0` tag before it published the release.
        ((), False, ('1.21.3', 'c' * 40)),
        (('v1.22.0-rc.0',), True, ('1.22.0_rc', 'b' * 40)),
        (('v1.22.0',), False, ('1.22.0', 'a' * 40)),
    ],
    ids=['unpublished', 'unpublished-development', 'published'])
@pytest.mark.asyncio
async def test_get_latest_github_package_requires_published_release(mocker: MockerFixture,
                                                                    requests_mock: NiquestsMocker,
                                                                    published: Collection[str],
                                                                    expected: tuple[str, str], *,
                                                                    development: bool) -> None:
    _patch_alloy_api(mocker, requests_mock, published)

    result = await get_latest_github_package(ALLOY_RELEASE_URL, ALLOY_EBUILD,
                                             LivecheckSettings(development_flag=development))

    assert result == expected


@pytest.mark.asyncio
async def test_get_latest_github_package_skips_tag_when_release_lookup_fails(
        mocker: MockerFixture, requests_mock: NiquestsMocker) -> None:
    _patch_alloy_api(mocker, requests_mock, (), missing_status=HTTPStatus.UNAUTHORIZED)

    result = await get_latest_github_package(ALLOY_RELEASE_URL, ALLOY_EBUILD, LivecheckSettings())

    assert result == ('1.21.3', 'c' * 40)


@pytest.mark.asyncio
async def test_get_latest_github_package_does_not_look_up_release_of_older_tag(
        mocker: MockerFixture, requests_mock: NiquestsMocker) -> None:
    api = 'https://api.github.com/repos/org/repo'
    mocker.patch('livecheck.utils.requests.get_api_credentials', return_value=None)
    _patch_github_api(
        mocker, {
            f'{api}/tags?per_page=100&page=1': [{
                'name': 'v1.0.1'
            }],
            f'{api}/git/refs/tags/v1.0.1': {
                'object': {
                    'type': 'commit',
                    'sha': 'a' * 40
                }
            }
        })
    requests_mock.get(f'{api}/releases/tags/v1.0.1', json={}, status_code=HTTPStatus.NOT_FOUND)

    result = await get_latest_github_package(
        'https://github.com/org/repo/releases/download/v1.0.2/repo.zip', 'dev-libs/repo-1.0.2',
        LivecheckSettings())

    assert result == ('1.0.1', 'a' * 40)


@pytest.mark.asyncio
async def test_get_latest_github_package_gives_up_after_too_many_unpublished_tags(
        mocker: MockerFixture, requests_mock: NiquestsMocker) -> None:
    api = 'https://api.github.com/repos/org/repo'
    mocker.patch('livecheck.utils.requests.get_api_credentials', return_value=None)
    _patch_github_api(mocker, {
        f'{api}/tags?per_page=100&page=1': [{
            'name': f'v1.0.{patch}'
        } for patch in range(6, -1, -1)]
    })
    for patch in range(1, 7):
        requests_mock.get(f'{api}/releases/tags/v1.0.{patch}',
                          json={},
                          status_code=HTTPStatus.NOT_FOUND)

    result = await get_latest_github_package(
        'https://github.com/org/repo/releases/download/v1.0.0/repo.zip', 'dev-libs/repo-1.0.0',
        LivecheckSettings())

    assert result == ('', '')


@pytest.mark.asyncio
async def test_get_latest_github_package_uses_archive_tag(mocker: MockerFixture) -> None:
    tags_response = mocker.Mock()
    tags_response.json.return_value = [{'name': 'helm-loki-7.0.0'}, {'name': 'v3.7.2'}]
    mocker.patch('livecheck.special.github.extract_owner_repo',
                 return_value=('https://github.com/grafana/loki', 'grafana', 'loki'))
    mocker.patch('livecheck.special.github.get_content', side_effect=[tags_response, None])
    settings = mocker.Mock()
    settings.regex_version = {}
    settings.restrict_version = {}
    settings.restrict_version_process = ''
    settings.stable_version = {}
    settings.transformations = {}
    settings.is_devel = lambda _: False

    result = await get_latest_github_package(
        'https://github.com/grafana/loki/archive/v3.7.1.tar.gz', 'app-admin/loki-3.7.1', settings)

    assert result == ('3.7.2', '')


@pytest.mark.parametrize(
    ('url', 'branch', 'owner', 'repo', 'commit_sha', 'commit_date', 'expected'),
    [
        ('https://github.com/username/repo', 'main', 'username', 'repo', 'abc123def456',
         '2024-06-01T12:34:56Z', ('abc123def456', '20240601')),
        ('https://github.com/username/repo', 'develop', 'username', 'repo', 'cafebabe',
         '2023-12-31T23:59:59Z', ('cafebabe', '20231231')),
        (
            'https://github.com/username/repo',
            'main',
            '',  # owner
            '',  # repo
            '',  # commit_sha
            '',  # commit_date
            ('', ''))
    ])
@pytest.mark.asyncio
async def test_get_latest_github_commit(mocker: MockerFixture, url: str, branch: str, owner: str,
                                        repo: str, commit_sha: str, commit_date: str,
                                        expected: tuple[str, str]) -> None:
    # Patch extract_owner_repo to control owner/repo extraction
    mocker.patch('livecheck.special.github.extract_owner_repo',
                 return_value=('', owner, repo) if owner and repo else ('', '', ''))
    # Patch get_latest_github_commit2 to control commit hash and date
    mock_commit2 = mocker.patch('livecheck.special.github.get_latest_github_commit2')
    if owner and repo:
        mock_commit2.return_value = (commit_sha, commit_date[:10].replace('-', ''))
    else:
        mock_commit2.return_value = ('', '')

    result = await get_latest_github_commit(url, branch)
    assert result == expected


@pytest.mark.parametrize(
    ('owner', 'repo', 'branch', 'commit_sha', 'commit_date', 'expected_sha', 'expected_date'),
    [
        ('username', 'repo', 'main', 'abc123def456', '2024-06-01T12:34:56Z', 'abc123def456',
         '20240601'),
        ('username', 'repo', 'main', 'cafebabe', '2023-12-31T23:59:59Z', 'cafebabe', '20231231'),
        ('username', 'repo', 'main', 'cafebabe123456', '2022-01-15T00:00:00Z', 'cafebabe123456',
         '20220115'),
        # Test with invalid date format (should fallback to first 10 chars)
        ('username', 'repo', 'main', 'bad', 'not-a-date', 'bad', 'not-a-date')
    ])
@pytest.mark.asyncio
async def test_get_latest_github_commit2_success(mocker: MockerFixture, owner: str, repo: str,
                                                 branch: str, commit_sha: str, commit_date: str,
                                                 expected_sha: str, expected_date: str) -> None:
    mock_response = mocker.Mock()
    mock_response.json.return_value = {
        'commit': {
            'sha': commit_sha,
            'commit': {
                'committer': {
                    'date': commit_date
                }
            }
        }
    }
    mocker.patch('livecheck.special.github.get_content', return_value=mock_response)
    result = await get_latest_github_commit2(owner, repo, branch)
    assert result == (expected_sha, expected_date)


@pytest.mark.asyncio
async def test_get_latest_github_commit2_quotes_branch_name(mocker: MockerFixture) -> None:
    mock_response = mocker.Mock()
    mock_response.json.return_value = {
        'commit': {
            'sha': 'abc123def456',
            'commit': {
                'committer': {
                    'date': '2024-06-01T12:34:56Z'
                }
            }
        }
    }
    get_content = mocker.patch('livecheck.special.github.get_content', return_value=mock_response)
    result = await get_latest_github_commit2('owner', 'repo', 'release/2.9')
    assert result == ('abc123def456', '20240601')
    get_content.assert_awaited_once_with(
        'https://api.github.com/repos/owner/repo/branches/release%2F2.9')


@pytest.mark.asyncio
async def test_get_latest_github_commit2_no_response(mocker: MockerFixture) -> None:
    mocker.patch('livecheck.special.github.get_content', return_value=None)
    result = await get_latest_github_commit2('owner', 'repo', 'main')
    assert result == ('', '')


@pytest.mark.asyncio
async def test_get_latest_github_commit2_missing_commit_key(mocker: MockerFixture) -> None:
    mock_response = mocker.Mock()
    mock_response.json.return_value = {}
    mocker.patch('livecheck.special.github.get_content', return_value=mock_response)
    with pytest.raises(KeyError):
        await get_latest_github_commit2('owner', 'repo', 'main')


@pytest.mark.parametrize(
    ('url', 'ebuild', 'branches_dict', 'expected_branch'),
    [
        # URL with /commits/<branch>
        ('https://github.com/user/repo/commits/main.atom', 'cat/pkg-1.0.0.ebuild', {}, 'main'),
        ('https://github.com/user/repo/commits/dev.atom', 'cat/pkg-1.0.0.ebuild', {}, 'dev'),
        # Branch from settings
        ('https://github.com/user/repo', 'cat/pkg-1.0.0.ebuild', {
            'cat/pkg': 'feature'
        }, 'feature'),
        # Default to master if is_sha returns True
        ('https://github.com/user/repo/abcdef', 'cat/pkg-1.0.0.ebuild', {}, 'master'),
        # No branch found
        ('https://github.com/user/repo', 'cat/pkg-1.0.0.ebuild', {}, '')
    ])
def test_get_branch(mocker: MockerFixture, url: str, ebuild: str, branches_dict: Mapping[str, str],
                    expected_branch: str) -> None:
    mocker.patch('livecheck.special.github.catpkg_catpkgsplit',
                 return_value=('cat/pkg', None, None, None))
    if url.endswith('/abcdef'):
        mocker.patch('livecheck.special.github.is_sha', return_value=True)
    else:
        mocker.patch('livecheck.special.github.is_sha', return_value=False)
    settings = mocker.Mock()
    settings.branches = branches_dict
    assert get_branch(url, ebuild, settings) == expected_branch


@pytest.mark.parametrize(
    ('url', 'ebuild', 'branch', 'force_sha', 'last_version', 'top_hash', 'hash_date', 'expected'),
    [
        # Case: branch found, get_latest_github_commit returns values, force_sha True
        (
            'https://github.com/user/repo',
            'cat/repo-1.0.0.ebuild',
            'main',
            True,
            '',  # last_version
            'abc123',
            '20240601',
            ('', 'abc123', '20240601')),
        # Case: branch found, get_latest_github_commit returns values, force_sha False.
        # The hash is kept because branch lookups only happen for commit-pinned ebuilds.
        (
            'https://github.com/user/repo',
            'cat/repo-1.0.0.ebuild',
            'main',
            False,
            '',  # last_version
            'abc123',
            '20240601',
            ('', 'abc123', '20240601')),
        # Case: no branch, get_latest_github_package returns values, force_sha True
        ('https://github.com/user/repo', 'cat/repo-2.0.0.ebuild', '', True, '2.0.0', 'deadbeef', '',
         ('2.0.0', 'deadbeef', '')),
        # Case: no branch, get_latest_github_package returns values, force_sha False
        ('https://github.com/user/repo', 'cat/repo-2.0.0.ebuild', '', False, '2.0.0', 'deadbeef',
         '', ('2.0.0', '', '')),
        # Case: branch found, get_latest_github_commit returns empty, force_sha True
        ('https://github.com/user/repo', 'cat/repo-3.0.0.ebuild', 'dev', True, '', '', '',
         ('', '', '')),
        # Case: no branch, get_latest_github_package returns empty, force_sha True
        ('https://github.com/user/repo', 'cat/repo-4.0.0.ebuild', '', True, '', '', '',
         ('', '', ''))
    ])
@pytest.mark.asyncio
async def test_get_latest_github(
        mocker: MockerFixture,
        url: str,
        ebuild: str,
        branch: str,
        force_sha: bool,  # ruff:ignore[boolean-annotated-positional-parameter]
        last_version: str,
        top_hash: str,
        hash_date: str,
        expected: tuple[str, str, str]) -> None:
    mocker.patch('livecheck.special.github.get_branch', return_value=branch)
    mock_commit = mocker.patch('livecheck.special.github.get_latest_github_commit')
    mock_package = mocker.patch('livecheck.special.github.get_latest_github_package')
    if branch:
        mock_commit.return_value = (top_hash, hash_date)
    else:
        mock_package.return_value = (last_version, top_hash)
    settings = mocker.Mock()
    result = await get_latest_github(url, ebuild, settings, force_sha=force_sha)
    assert result == expected


@pytest.mark.parametrize(
    ('remote', 'ebuild', 'owner', 'repo', 'expected_version', 'expected_sha'),
    [
        ('username/repo', 'cat/repo-1.0.0.ebuild', 'username', 'repo', '1.0.0',
         'deadbeef1234567890'),
        (
            'username/repo',
            'cat/repo-2.0.0.ebuild',
            '',  # owner
            '',  # repo
            '',  # expected_version
            ''  # expected_sha
        )
    ])
@pytest.mark.asyncio
async def test_get_latest_github_metadata(mocker: MockerFixture, remote: str, ebuild: str,
                                          owner: str, repo: str, expected_version: str,
                                          expected_sha: str) -> None:
    mock_get_latest_github_package = mocker.patch(
        'livecheck.special.github.get_latest_github_package')
    mock_settings = mocker.Mock()
    mock_url = f'https://github.com/{remote}'
    if owner and repo:
        mock_get_latest_github_package.return_value = (expected_version, expected_sha)
    else:
        mock_get_latest_github_package.return_value = ('', '')
    result = await get_latest_github_metadata(remote, ebuild, mock_settings)
    assert result == (expected_version, expected_sha)
    mock_get_latest_github_package.assert_called_once_with(mock_url, ebuild, mock_settings)


@pytest.mark.asyncio
async def test_get_latest_github_package_uses_archive_tag_no_extension(
        mocker: MockerFixture) -> None:
    tags_response = mocker.Mock()
    tags_response.json.return_value = []
    mocker.patch('livecheck.special.github.extract_owner_repo',
                 return_value=('https://github.com/owner/repo', 'owner', 'repo'))
    mocker.patch('livecheck.special.github.get_content', side_effect=[tags_response, None])
    mock_get_last_version = mocker.patch('livecheck.special.github.get_last_version',
                                         return_value=None)
    result = await get_latest_github_package('https://github.com/owner/repo/archive/v1.0.0',
                                             'cat/repo-1.0.0.ebuild', mocker.Mock(branches={}))
    assert result == ('', '')
    assert mock_get_last_version.call_args.kwargs.get('version_reference') == 'v1.0.0'


@pytest.mark.asyncio
async def test_get_latest_github_package_uses_codeload_tag(mocker: MockerFixture) -> None:
    tags_response = mocker.Mock()
    tags_response.json.return_value = []
    mocker.patch('livecheck.special.github.extract_owner_repo',
                 return_value=('https://codeload.github.com/owner', 'codeload', 'owner'))
    mocker.patch('livecheck.special.github.get_content', side_effect=[tags_response, None])
    mock_get_last_version = mocker.patch('livecheck.special.github.get_last_version',
                                         return_value=None)
    result = await get_latest_github_package(
        'https://codeload.github.com/owner/repo/tar.gz/refs/tags/v2.3.4', 'cat/repo-2.3.4.ebuild',
        mocker.Mock(branches={}))
    assert result == ('', '')
    assert mock_get_last_version.call_args.kwargs.get('version_reference') == 'v2.3.4'


@pytest.mark.asyncio
async def test_get_latest_github_package_annotated_tag_no_response(mocker: MockerFixture) -> None:
    tags_response = mocker.Mock()
    tags_response.json.return_value = []
    ref_response = mocker.Mock()
    ref_response.json.return_value = {
        'object': {
            'type': 'tag',
            'url': 'https://api.github.com/repos/owner/repo/git/tags/abc123'
        }
    }
    mocker.patch('livecheck.special.github.get_content',
                 side_effect=[tags_response, ref_response, None])
    mocker.patch('livecheck.special.github.extract_owner_repo',
                 return_value=('domain', 'owner', 'repo'))
    mocker.patch('livecheck.special.github.get_last_version',
                 return_value={
                     'id': 'v1.0.0',
                     'version': '1.0.0'
                 })
    result = await get_latest_github_package('', 'category/repo-1.0.0.ebuild',
                                             mocker.Mock(branches={}))
    assert result == ('1.0.0', '')


@pytest.mark.asyncio
async def test_get_latest_github_package_annotated_tag_success(mocker: MockerFixture) -> None:
    tags_response = mocker.Mock()
    tags_response.json.return_value = []
    ref_response = mocker.Mock()
    ref_response.json.return_value = {
        'object': {
            'type': 'tag',
            'url': 'https://api.github.com/repos/owner/repo/git/tags/abc123'
        }
    }
    tag_response = mocker.Mock()
    tag_response.json.return_value = {'object': {'sha': 'def456abc789'}}
    mocker.patch('livecheck.special.github.get_content',
                 side_effect=[tags_response, ref_response, tag_response])
    mocker.patch('livecheck.special.github.extract_owner_repo',
                 return_value=('domain', 'owner', 'repo'))
    mocker.patch('livecheck.special.github.get_last_version',
                 return_value={
                     'id': 'v1.0.0',
                     'version': '1.0.0'
                 })
    result = await get_latest_github_package('', 'category/repo-1.0.0.ebuild',
                                             mocker.Mock(branches={}))
    assert result == ('1.0.0', 'def456abc789')


@pytest.mark.asyncio
async def test_get_github_branch_for_commit_non_numeric_version(mocker: MockerFixture) -> None:
    mocker.patch('livecheck.special.github.extract_owner_repo',
                 return_value=('https://github.com/org/repo', 'org', 'repo'))
    ahead_response = mocker.Mock()
    ahead_response.json.return_value = {'status': 'ahead'}
    mocker.patch('livecheck.special.github.get_content', return_value=ahead_response)
    result = await get_github_branch_for_commit('https://github.com/org/repo/releases', 'main',
                                                'a' * 40)
    assert result == 'main'


@pytest.mark.asyncio
async def test_get_github_branch_for_commit_returns_empty_without_owner(
        mocker: MockerFixture) -> None:
    mocker.patch('livecheck.special.github.extract_owner_repo', return_value=('', '', ''))
    get_content = mocker.patch('livecheck.special.github.get_content')
    result = await get_github_branch_for_commit('https://example.com', '2.9', 'a' * 40)
    assert not result
    get_content.assert_not_called()


@pytest.mark.asyncio
async def test_get_github_branch_for_commit_skips_when_get_content_falsy(
        mocker: MockerFixture) -> None:
    mocker.patch('livecheck.special.github.extract_owner_repo',
                 return_value=('https://github.com/org/repo', 'org', 'repo'))
    branch_response = mocker.Mock()
    ahead_response = mocker.Mock()
    ahead_response.json.return_value = {'status': 'identical'}
    # First candidate's branch check fails; the second candidate resolves.
    mocker.patch('livecheck.special.github.get_content',
                 side_effect=[None, branch_response, ahead_response])
    result = await get_github_branch_for_commit('https://github.com/org/repo/releases', '2.9',
                                                'a' * 40)
    assert result == 'v2.9'


@pytest.mark.asyncio
async def test_get_github_branch_for_commit_skips_when_compare_falsy(mocker: MockerFixture) -> None:
    mocker.patch('livecheck.special.github.extract_owner_repo',
                 return_value=('https://github.com/org/repo', 'org', 'repo'))
    branch_response = mocker.Mock()

    # Every candidate exists as a branch, but no compare request succeeds.
    def _get_content(url: str) -> Mock | None:
        return branch_response if '/branches/' in url else None

    mocker.patch('livecheck.special.github.get_content', side_effect=_get_content)
    result = await get_github_branch_for_commit('https://github.com/org/repo/releases', '2.9',
                                                'a' * 40)
    assert not result


@pytest.mark.asyncio
async def test_get_github_branch_for_commit_skips_unreachable_status(mocker: MockerFixture) -> None:
    mocker.patch('livecheck.special.github.extract_owner_repo',
                 return_value=('https://github.com/org/repo', 'org', 'repo'))
    branch_response = mocker.Mock()
    behind = mocker.Mock()
    behind.json.return_value = {'status': 'behind'}
    ahead = mocker.Mock()
    ahead.json.return_value = {'status': 'ahead'}
    # Each candidate first passes the branch-existence check, then the compare check.
    mocker.patch('livecheck.special.github.get_content',
                 side_effect=[branch_response, behind, branch_response, ahead])
    result = await get_github_branch_for_commit('https://github.com/org/repo/releases', '2.9',
                                                'a' * 40)
    assert result == 'v2.9'


@pytest.mark.asyncio
async def test_get_github_branch_for_commit_skips_tag_only_candidate(mocker: MockerFixture) -> None:
    mocker.patch('livecheck.special.github.extract_owner_repo',
                 return_value=('https://github.com/composer/composer', 'composer', 'composer'))
    # No candidate exists as a branch (every branch-existence check returns falsy), so even
    # though the version tag would compare as identical, no branch is returned.
    mocker.patch('livecheck.special.github.get_content', return_value=None)
    result = await get_github_branch_for_commit('https://github.com/composer/composer/releases',
                                                '2.10.1',
                                                '39ee8baff8e97a1b657bbfcd6a236ff93a5efbb2')
    assert not result


@pytest.mark.asyncio
@pytest.mark.parametrize(('status', 'expected'), [('ahead', 'main'), ('diverged', '')])
async def test_get_github_branch_for_commit_falls_back_to_default_branch(
        mocker: MockerFixture, status: str, expected: str) -> None:
    responses = {
        'https://api.github.com/repos/composer/composer': {
            'default_branch': 'main'
        },
        'https://api.github.com/repos/composer/composer/compare/'
        'e52c65bed1de6aa272cdde4b7725ca6653d7b06a...main': {
            'status': status
        }
    }

    def fake_get_content(url: str) -> Mock | None:
        if url not in responses:
            return None
        response: Mock = mocker.Mock()
        response.json.return_value = responses[url]
        return response

    mocker.patch('livecheck.special.github.get_content', side_effect=fake_get_content)
    result = await get_github_branch_for_commit('https://github.com/composer/composer/releases',
                                                '2.11.0',
                                                'e52c65bed1de6aa272cdde4b7725ca6653d7b06a')
    assert result == expected


@pytest.mark.asyncio
async def test_get_github_branch_for_commit_returns_empty_when_no_candidate_matches(
        mocker: MockerFixture) -> None:
    mocker.patch('livecheck.special.github.extract_owner_repo',
                 return_value=('https://github.com/org/repo', 'org', 'repo'))
    behind = mocker.Mock()
    behind.json.return_value = {'status': 'behind'}
    mocker.patch('livecheck.special.github.get_content', return_value=behind)
    result = await get_github_branch_for_commit('https://github.com/org/repo/releases', '2.9',
                                                'a' * 40)
    assert not result


def _patch_github_api(mocker: MockerFixture, responses: Mapping[str, Any]) -> None:
    def fake_get_content(url: str) -> Mock:
        response: Mock = mocker.Mock()
        response.json.return_value = responses[url]
        return response

    mocker.patch('livecheck.special.github.get_content', side_effect=fake_get_content)


ALLOY_API = 'https://api.github.com/repos/grafana/alloy'
ALLOY_EBUILD = 'app-metrics/alloy-bin-1.21.3-r1'
ALLOY_RELEASE_URL = (
    'https://github.com/grafana/alloy/releases/download/v1.21.3/alloy-linux-amd64.zip')
ALLOY_TAGS = {'v1.22.0': 'a' * 40, 'v1.22.0-rc.0': 'b' * 40, 'v1.21.3': 'c' * 40}


def _patch_alloy_api(mocker: MockerFixture,
                     requests_mock: NiquestsMocker,
                     published: Collection[str],
                     *,
                     missing_status: HTTPStatus = HTTPStatus.NOT_FOUND) -> None:
    mocker.patch('livecheck.utils.requests.get_api_credentials', return_value=None)
    responses: dict[str, Any] = {
        f'{ALLOY_API}/tags?per_page=100&page=1': [{
            'name': tag,
            'commit': {
                'sha': sha
            }
        } for tag, sha in ALLOY_TAGS.items()]
    }
    for (tag, sha), day in zip(ALLOY_TAGS.items(), (13, 5, 1), strict=True):
        responses[f'{ALLOY_API}/commits/{sha}'] = {
            'commit': {
                'committer': {
                    'date': f'2026-11-{day:02d}T00:00:00Z'
                }
            }
        }
        responses[f'{ALLOY_API}/git/refs/tags/{tag}'] = {'object': {'type': 'commit', 'sha': sha}}
        requests_mock.get(f'{ALLOY_API}/releases/tags/{tag}',
                          json={},
                          status_code=HTTPStatus.OK if tag in published else missing_status)
    _patch_github_api(mocker, responses)


@pytest.mark.asyncio
async def test_get_latest_github_package_skips_tag_older_than_packaged_tag(
        mocker: MockerFixture) -> None:
    api = 'https://api.github.com/repos/safishamsi/graphify'
    # `v1.0.0` sorts highest but was cut months before the packaged `v0.9.55`, so it is stale.
    _patch_github_api(
        mocker, {
            f'{api}/tags?per_page=100&page=1': [{
                'name': 'v1.0.0',
                'commit': {
                    'sha': 'a' * 40
                }
            }, {
                'name': 'v0.9.56',
                'commit': {
                    'sha': 'c' * 40
                }
            }, {
                'name': 'v0.9.55',
                'commit': {
                    'sha': 'b' * 40
                }
            }],
            f'{api}/commits/{"a" * 40}': {
                'commit': {
                    'committer': {
                        'date': '2026-04-05T21:40:34Z'
                    }
                }
            },
            f'{api}/commits/{"b" * 40}': {
                'commit': {
                    'committer': {
                        'date': '2026-09-05T21:15:39Z'
                    }
                }
            },
            f'{api}/commits/{"c" * 40}': {
                'commit': {
                    'committer': {
                        'date': '2026-09-06T10:00:00Z'
                    }
                }
            },
            f'{api}/git/refs/tags/v0.9.56': {
                'object': {
                    'type': 'commit',
                    'sha': 'c' * 40
                }
            }
        })

    result = await get_latest_github_package('https://github.com/safishamsi/graphify',
                                             'dev-util/graphify-0.9.55', LivecheckSettings())

    assert result == ('0.9.56', 'c' * 40)


@pytest.mark.asyncio
async def test_get_latest_github_package_gives_up_after_too_many_stale_tags(
        mocker: MockerFixture) -> None:
    api = 'https://api.github.com/repos/org/scripts'
    # Portage sorts `1.099` above `1.0111`, yet every such tag is older than the packaged one.
    stale = [f'1.0{n}' for n in (99, 96, 92, 88, 86, 85)]
    responses: dict[str, Any] = {
        f'{api}/tags?per_page=100&page=1': [{
            'name': tag,
            'commit': {
                'sha': f'{n:040x}'
            }
        } for n, tag in enumerate([*stale, '1.0111'], start=1)],
        f'{api}/commits/{len(stale) + 1:040x}': {
            'commit': {
                'committer': {
                    'date': '2026-07-12T00:00:00Z'
                }
            }
        }
    }
    responses.update({
        f'{api}/commits/{n:040x}': {
            'commit': {
                'committer': {
                    'date': f'2025-01-{n:02d}T00:00:00Z'
                }
            }
        }
        for n in range(1,
                       len(stale) + 1)
    })
    _patch_github_api(mocker, responses)

    result = await get_latest_github_package(
        'https://github.com/org/scripts/releases/download/1.0111/x.zip',
        'dev-util/scripts-bin-1.0111', LivecheckSettings())

    assert result == ('', '')


@pytest.mark.asyncio
async def test_get_latest_github_package_reads_more_pages_until_packaged_tag(
        mocker: MockerFixture) -> None:
    api = 'https://api.github.com/repos/golang/go'
    # A full first page of dated `weekly.*` tags hides the releases on the next page.
    _patch_github_api(
        mocker, {
            f'{api}/tags?per_page=100&page=1': [{
                'name': f'weekly.2012-03-{day:02d}',
                'commit': {
                    'sha': 'a' * 40
                }
            } for day in range(100)],
            f'{api}/tags?per_page=100&page=2': [{
                'name': 'go1.27.2',
                'commit': {
                    'sha': 'b' * 40
                }
            }, {
                'name': 'go1.27.1',
                'commit': {
                    'sha': 'c' * 40
                }
            }],
            f'{api}/commits/{"b" * 40}': {
                'commit': {
                    'committer': {
                        'date': '2026-09-01T00:00:00Z'
                    }
                }
            },
            f'{api}/commits/{"c" * 40}': {
                'commit': {
                    'committer': {
                        'date': '2026-08-01T00:00:00Z'
                    }
                }
            },
            f'{api}/git/refs/tags/go1.27.2': {
                'object': {
                    'type': 'commit',
                    'sha': 'b' * 40
                }
            }
        })

    result = await get_latest_github_package('https://github.com/golang/go', 'dev-lang/go-1.27.1',
                                             LivecheckSettings())

    assert result == ('1.27.2', 'b' * 40)


@pytest.mark.asyncio
async def test_get_latest_github_pinned_commit_is_tag_without_newer_release(
        mocker: MockerFixture) -> None:
    sha = '6b0e43f341195e203754e08f850e437ff2fc09f9'
    _patch_github_api(
        mocker, {
            'https://api.github.com/repos/ROCm/rocm-systems/tags?per_page=100&page=1': [{
                'name': 'therock-10.0',
                'commit': {
                    'sha': sha
                }
            }, {
                'name': 'rocm-7.2.4',
                'commit': {
                    'sha': 'd' * 40
                }
            }]
        })
    mock_commit = mocker.patch('livecheck.special.github.get_latest_github_commit')

    result = await get_latest_github(f'https://github.com/ROCm/rocm-systems/archive/{sha}.tar.gz',
                                     'dev-libs/rocm-core-10.0.0',
                                     LivecheckSettings(),
                                     force_sha=False)

    # The pinned commit is a release tag, so the branch head must not bump the revision.
    assert result == ('10.0.0', '', '')
    mock_commit.assert_not_called()


@pytest.mark.asyncio
async def test_get_latest_github_pinned_commit_is_tag_with_newer_release(
        mocker: MockerFixture) -> None:
    sha = '6b0e43f341195e203754e08f850e437ff2fc09f9'
    _patch_github_api(
        mocker, {
            'https://api.github.com/repos/ROCm/rocm-systems/tags?per_page=100&page=1': [{
                'name': 'therock-10.1',
                'commit': {
                    'sha': 'e' * 40
                }
            }, {
                'name': 'therock-10.0',
                'commit': {
                    'sha': sha
                }
            }, {
                'name': 'rocm-7.2.4',
                'commit': {
                    'sha': 'd' * 40
                }
            }]
        })
    mocker.patch('livecheck.special.github.get_latest_github_commit')

    result = await get_latest_github(f'https://github.com/ROCm/rocm-systems/archive/{sha}.tar.gz',
                                     'dev-libs/rocm-core-10.0.0',
                                     LivecheckSettings(),
                                     force_sha=False)

    assert result == ('10.1', 'e' * 40, '')


@pytest.mark.asyncio
async def test_get_latest_github_pinned_commit_not_a_tag_uses_branch(mocker: MockerFixture) -> None:
    sha = 'f' * 40
    _patch_github_api(
        mocker, {
            'https://api.github.com/repos/org/repo/tags?per_page=100&page=1': [{
                'name': 'v1.0',
                'commit': {
                    'sha': 'a' * 40
                }
            }]
        })
    mock_commit = mocker.patch('livecheck.special.github.get_latest_github_commit',
                               return_value=('abc123', '20260906'))
    url = f'https://github.com/org/repo/archive/{sha}.tar.gz'

    result = await get_latest_github(url,
                                     'cat/repo-1.0_p20260101',
                                     LivecheckSettings(),
                                     force_sha=False)

    assert result == ('', 'abc123', '20260906')
    mock_commit.assert_called_once_with(url, 'master')


@pytest.mark.asyncio
async def test_get_latest_github_package_stops_at_the_tag_page_limit(mocker: MockerFixture) -> None:
    api = 'https://api.github.com/repos/org/repo'
    # The packaged tag sits on no page, so every page is full and paging only stops at the limit.
    # A sixth page is deliberately absent from the responses, as requesting it must not happen.
    responses: dict[str, Any] = {
        f'{api}/tags?per_page=100&page={page}': [{
            'name': f'v1.0.{tag}',
            'commit': {
                'sha': f'{tag:040x}'
            }
        } for tag in range((page - 1) * 100 + 1, page * 100 + 1)]
        for page in range(1, 6)
    }
    responses[f'{api}/git/refs/tags/v1.0.500'] = {
        'object': {
            'type': 'commit',
            'sha': f'{500:040x}'
        }
    }
    _patch_github_api(mocker, responses)

    result = await get_latest_github_package('https://github.com/org/repo', 'dev-libs/repo-2.0.0',
                                             LivecheckSettings())

    assert result == ('1.0.500', f'{500:040x}')


@pytest.mark.parametrize('commit_json', [None, {}], ids=['unreadable', 'no-date'])
@pytest.mark.asyncio
async def test_get_latest_github_package_accepts_tag_when_commit_date_is_unknown(
        mocker: MockerFixture, commit_json: dict[str, Any] | None) -> None:
    api = 'https://api.github.com/repos/org/repo'
    responses: dict[str, Any] = {
        f'{api}/tags?per_page=100&page=1': [{
            'name': 'v1.0.0',
            'commit': {
                'sha': 'a' * 40
            }
        }, {
            'name': 'v0.9.55',
            'commit': {
                'sha': 'b' * 40
            }
        }],
        f'{api}/git/refs/tags/v1.0.0': {
            'object': {
                'type': 'commit',
                'sha': 'a' * 40
            }
        }
    }

    def fake_get_content(url: str) -> Mock | None:
        response: Mock = mocker.Mock()
        if '/commits/' in url:
            if commit_json is None:
                return None
            response.json.return_value = commit_json
            return response
        response.json.return_value = responses[url]
        return response

    mocker.patch('livecheck.special.github.get_content', side_effect=fake_get_content)

    result = await get_latest_github_package('https://github.com/org/repo', 'dev-libs/repo-0.9.55',
                                             LivecheckSettings())

    # With no date for the packaged tag, the highest tag is taken rather than dropped as stale.
    assert result == ('1.0.0', 'a' * 40)


@pytest.mark.asyncio
async def test_get_latest_github_pinned_commit_falls_back_when_tags_unreadable(
        mocker: MockerFixture) -> None:
    sha = 'f' * 40
    # No tag page can be read, so the pinned commit cannot be recognised as a tag.
    mocker.patch('livecheck.special.github.get_content', return_value=None)
    mock_commit = mocker.patch('livecheck.special.github.get_latest_github_commit',
                               return_value=('abc123', '20260906'))
    url = f'https://github.com/org/repo/archive/{sha}.tar.gz'

    result = await get_latest_github(url,
                                     'cat/repo-1.0_p20260101',
                                     LivecheckSettings(),
                                     force_sha=False)

    assert result == ('', 'abc123', '20260906')
    mock_commit.assert_called_once_with(url, 'master')


@pytest.mark.asyncio
async def test_get_latest_github_pinned_commit_tag_is_not_a_version(mocker: MockerFixture) -> None:
    sha = 'f' * 40
    # The pinned commit does have a tag, yet `nightly` names no version to compare against.
    _patch_github_api(
        mocker, {
            'https://api.github.com/repos/org/repo/tags?per_page=100&page=1': [{
                'name': 'nightly',
                'commit': {
                    'sha': sha
                }
            }]
        })
    mock_commit = mocker.patch('livecheck.special.github.get_latest_github_commit',
                               return_value=('abc123', '20260906'))
    url = f'https://github.com/org/repo/archive/{sha}.tar.gz'

    result = await get_latest_github(url,
                                     'cat/repo-1.0_p20260101',
                                     LivecheckSettings(),
                                     force_sha=False)

    assert result == ('', 'abc123', '20260906')
    mock_commit.assert_called_once_with(url, 'master')
