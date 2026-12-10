# ruff:file-ignore[boolean-positional-value-in-call]
from __future__ import annotations

from typing import TYPE_CHECKING, Any
import json
import operator

import pytest

from livecheck.settings import (
    TYPE_CHANGELOG,
    TYPE_DIRECTORY,
    TYPE_REGEX,
    LivecheckSettings,
    UnknownTransformationFunction,
    check_instance,
    gather_settings,
)

if TYPE_CHECKING:
    from pathlib import Path
    from unittest.mock import Mock

    from pytest_mock import MockerFixture


def test_livecheck_settings_defaults() -> None:
    s = LivecheckSettings()
    assert isinstance(s.branches, dict)
    assert isinstance(s.custom_livechecks, dict)
    assert isinstance(s.dotnet_projects, dict)
    assert isinstance(s.go_sum_uri, dict)
    assert isinstance(s.type_packages, dict)
    assert isinstance(s.no_auto_update, set)
    assert isinstance(s.sha_sources, dict)
    assert isinstance(s.transformations, dict)
    assert isinstance(s.yarn_base_packages, dict)
    assert isinstance(s.yarn_packages, dict)
    assert isinstance(s.jetbrains_packages, dict)
    assert isinstance(s.keep_old, dict)
    assert isinstance(s.gomodule_ignore_errors, dict)
    assert isinstance(s.gomodule_packages, dict)
    assert isinstance(s.gomodule_path, dict)
    assert isinstance(s.nodejs_packages, dict)
    assert isinstance(s.nodejs_path, dict)
    assert isinstance(s.nodejs_package_managers, dict)
    assert isinstance(s.nodejs_omit_dev, dict)
    assert isinstance(s.nodejs_workspaces, dict)
    assert isinstance(s.archive_modes, dict)
    assert isinstance(s.development, dict)
    assert isinstance(s.composer_packages, dict)
    assert isinstance(s.composer_path, dict)
    assert isinstance(s.maven_packages, dict)
    assert isinstance(s.maven_path, dict)
    assert isinstance(s.regex_version, dict)
    assert isinstance(s.restrict_version, dict)
    assert isinstance(s.sync_version, dict)
    assert isinstance(s.stable_version, dict)
    assert isinstance(s.request_headers, dict)
    assert isinstance(s.request_params, dict)
    assert isinstance(s.request_method, dict)
    assert isinstance(s.request_data, dict)
    assert isinstance(s.regex_multiline, dict)
    assert s.auto_update_flag is False
    assert s.debug_flag is False
    assert s.development_flag is False
    assert s.git_flag is False
    assert s.keep_old_flag is False
    assert s.progress_flag is False
    assert s.default_package_manager == 'npm'
    assert not s.restrict_version_process


def test_is_devel_returns_flag_when_not_in_development() -> None:
    s = LivecheckSettings(development_flag=True)
    assert s.is_devel('cat/pkg') is True


def test_is_devel_returns_value_from_development_dict() -> None:
    s = LivecheckSettings(development={'cat/pkg': False}, development_flag=True)
    assert s.is_devel('cat/pkg') is False


def test_is_devel_returns_default_when_not_set() -> None:
    s = LivecheckSettings()
    assert s.is_devel('cat/pkg') is False


def test_get_package_manager_defaults_to_global() -> None:
    s = LivecheckSettings(default_package_manager='pnpm')
    assert s.get_package_manager('cat/pkg') == 'pnpm'


def test_get_package_manager_returns_override() -> None:
    s = LivecheckSettings(nodejs_package_managers={'cat/pkg': 'yarn'})
    assert s.get_package_manager('cat/pkg') == 'yarn'


def test_get_archive_mode_defaults_to_version() -> None:
    assert LivecheckSettings().get_archive_mode('cat/pkg') == 'version'


def test_get_archive_mode_returns_override() -> None:
    s = LivecheckSettings(archive_modes={'cat/pkg': 'lockfile'})
    assert s.get_archive_mode('cat/pkg') == 'lockfile'


def test_omit_dev_dependencies_defaults_to_false() -> None:
    assert LivecheckSettings().omit_dev_dependencies('cat/pkg') is False


def test_omit_dev_dependencies_returns_override() -> None:
    s = LivecheckSettings(nodejs_omit_dev={'cat/pkg': True})
    assert s.omit_dev_dependencies('cat/pkg') is True


def test_dist_settings_for_returns_none_without_configuration() -> None:
    s = LivecheckSettings()
    assert s.dist_settings_for('cat/pkg') is None


def test_dist_settings_for_returns_global() -> None:
    s = LivecheckSettings(dist_github_repository='Tatsh/livecheck', dist_github_release='dist')
    settings = s.dist_settings_for('cat/pkg')
    assert settings is not None
    assert settings.repository == 'Tatsh/livecheck'
    assert settings.release == 'dist'
    assert settings.force is False


def test_dist_settings_for_per_package_overrides_global() -> None:
    s = LivecheckSettings(dist_github_repository='Tatsh/global',
                          dist_github_release='global-release',
                          dist_github_repositories={'cat/pkg': 'Tatsh/specific'},
                          dist_github_releases={'cat/pkg': 'specific-release'},
                          dist_force_upload_flag=True)
    settings = s.dist_settings_for('cat/pkg')
    assert settings is not None
    assert settings.repository == 'Tatsh/specific'
    assert settings.release == 'specific-release'
    assert settings.force is True


def test_dist_settings_for_returns_none_when_release_missing() -> None:
    s = LivecheckSettings(dist_github_repository='Tatsh/livecheck')
    assert s.dist_settings_for('cat/pkg') is None


def test_livecheck_settings_mutable_fields_are_independent() -> None:
    s1 = LivecheckSettings()
    s2 = LivecheckSettings()
    s1.branches['foo'] = 'bar'
    assert 'foo' not in s2.branches


def test_livecheck_settings_repr_and_eq() -> None:
    s1 = LivecheckSettings(branches={'a': 'b'})
    s2 = LivecheckSettings(branches={'a': 'b'})
    assert repr(s1).startswith('LivecheckSettings(')
    assert s1 == s2


def test_livecheck_settings_custom_livechecks_and_types() -> None:
    s = LivecheckSettings(custom_livechecks={'cat/pkg': ('url', 'regex')},
                          type_packages={'cat/pkg': TYPE_REGEX})
    assert s.custom_livechecks['cat/pkg'] == ('url', 'regex')
    assert s.type_packages['cat/pkg'] == TYPE_REGEX


@pytest.fixture
def mock_utils(mocker: MockerFixture) -> Any:
    # Patch livecheck.utils with a dummy transformation function
    module = mocker.patch('livecheck.utils')
    module.utils_tf = operator.itemgetter(slice(None, None, -1))
    return module


def make_json_file(tmp_path: Path, rel_path: Path | str, data: Any) -> Path:
    file_path = tmp_path / rel_path
    file_path.parent.mkdir(parents=True, exist_ok=True)
    file_path.write_text(json.dumps(data))
    return file_path


def test_gather_settings_basic(tmp_path: Path) -> None:
    data = {'type': TYPE_REGEX, 'url': 'https://example.com', 'regex': 'v([0-9.]+)'}
    make_json_file(tmp_path, 'cat/pkg/livecheck.json', data)
    result = gather_settings(tmp_path)
    assert 'cat/pkg' in result.custom_livechecks
    assert result.custom_livechecks['cat/pkg'] == ('https://example.com', 'v([0-9.]+)')
    assert result.type_packages['cat/pkg'] == TYPE_REGEX


def test_gather_settings_type_changelog_with_url(tmp_path: Path, mocker: MockerFixture) -> None:
    logger = mocker.patch('livecheck.settings.log')
    data = {'type': TYPE_CHANGELOG, 'url': 'https://example.com/CHANGELOG.md'}
    make_json_file(tmp_path, 'cat/pkg/livecheck.json', data)
    result = gather_settings(tmp_path)
    logger.error.assert_not_called()
    assert result.custom_livechecks['cat/pkg'] == ('https://example.com/CHANGELOG.md', '')
    assert result.type_packages['cat/pkg'] == TYPE_CHANGELOG


def test_gather_settings_with_transformation_function(tmp_path: Path) -> None:
    data = {
        'type': TYPE_REGEX,
        'url': 'https://example.com',
        'regex': 're3_v([0-9.]+)',
        'transformation_function': 'handle_re'
    }
    make_json_file(tmp_path, 'cat/pkg/livecheck.json', data)
    result = gather_settings(tmp_path)
    assert 'cat/pkg' in result.transformations
    assert callable(result.transformations['cat/pkg'])
    assert result.transformations['cat/pkg']('re3_v1') == '1'


def test_gather_settings_with_utils_transformation(tmp_path: Path, mocker: MockerFixture,
                                                   mock_utils: Mock) -> None:
    # Patch special.handlers to not have the function, so it falls back to utils
    data = {
        'type': TYPE_REGEX,
        'url': 'https://example.com',
        'regex': 'v([0-9.]+)',
        'transformation_function': 'dash_to_underscore'
    }
    make_json_file(tmp_path, 'cat/pkg/livecheck.json', data)
    result = gather_settings(tmp_path)
    assert 'cat/pkg' in result.transformations
    assert result.transformations['cat/pkg']('a-b-c') == 'a_b_c'


def test_gather_settings_unknown_transformation(tmp_path: Path, mocker: MockerFixture) -> None:
    data = {
        'type': TYPE_REGEX,
        'url': 'https://example.com',
        'regex': 'v([0-9.]+)',
        'transformation_function': 'not_found'
    }
    make_json_file(tmp_path, 'cat/pkg/livecheck.json', data)
    with pytest.raises(UnknownTransformationFunction):
        gather_settings(tmp_path)


def test_gather_settings_handles_various_fields(tmp_path: Path) -> None:
    data = {
        'type': TYPE_DIRECTORY,
        'url': 'https://example.com/dir',
        'branch': 'main',
        'no_auto_update': True,
        'sha_source': 'https://example.com/sha',
        'yarn_base_package': 'foo',
        'yarn_packages': ['bar', 'baz'],
        'go_sum_uri': 'https://example.com/go.sum',
        'dotnet_project': 'proj.csproj',
        'dotnet_packages': True,
        'dist_github_repository': 'Tatsh/livecheck',
        'dist_github_release': 'dist',
        'jetbrains': True,
        'keep_old': True,
        'gomodule': True,
        'gomodule_ignore_errors': True,
        'gomodule_path': 'mod/path',
        'nodejs': True,
        'nodejs_path': ['node/path', 'mobile', 'docs/site'],
        'nodejs_package_manager': 'yarn',
        'nodejs_omit_dev': True,
        'archive_mode': 'lockfile',
        'development': True,
        'composer': True,
        'composer_path': 'composer/path',
        'crates': True,
        'crates_path': 'rust/path',
        'maven': True,
        'maven_path': 'maven/path',
        'pattern_version': r'v(\d+)',
        'replace_version': r'\1',
        'restrict_version': 'major',
        'sync_version': 'sync',
        'stable_version': r'stable'
    }
    make_json_file(tmp_path, 'cat/pkg/livecheck.json', data)
    result = gather_settings(tmp_path)
    assert result.branches['cat/pkg'] == 'main'
    assert 'cat/pkg' in result.no_auto_update
    assert result.sha_sources['cat/pkg'] == 'https://example.com/sha'
    assert result.yarn_base_packages['cat/pkg'] == 'foo'
    assert result.yarn_packages['cat/pkg'] == {'bar', 'baz'}
    assert result.go_sum_uri['cat/pkg'] == 'https://example.com/go.sum'
    assert result.dotnet_projects['cat/pkg'] == 'proj.csproj'
    assert result.dotnet_packages['cat/pkg'] is True
    assert result.dist_github_repositories['cat/pkg'] == 'Tatsh/livecheck'
    assert result.dist_github_releases['cat/pkg'] == 'dist'
    assert result.jetbrains_packages['cat/pkg'] is True
    assert result.keep_old['cat/pkg'] is True
    assert result.gomodule_ignore_errors['cat/pkg'] is True
    assert result.gomodule_packages['cat/pkg'] is True
    assert result.gomodule_path['cat/pkg'] == 'mod/path'
    assert result.nodejs_packages['cat/pkg'] is True
    assert result.nodejs_path['cat/pkg'] == 'node/path'
    assert result.nodejs_package_managers['cat/pkg'] == 'yarn'
    assert result.nodejs_omit_dev['cat/pkg'] is True
    assert result.nodejs_workspaces['cat/pkg'] == ('mobile', 'docs/site')
    assert result.archive_modes['cat/pkg'] == 'lockfile'
    assert result.development['cat/pkg'] is True
    assert result.composer_packages['cat/pkg'] is True
    assert result.composer_path['cat/pkg'] == 'composer/path'
    assert result.crates_packages['cat/pkg'] is True
    assert result.crates_path['cat/pkg'] == 'rust/path'
    assert result.maven_packages['cat/pkg'] is True
    assert result.maven_path['cat/pkg'] == 'maven/path'
    assert result.regex_version['cat/pkg'] == (r'v(\d+)', r'\1')
    assert result.restrict_version['cat/pkg'] == 'major'
    assert result.sync_version['cat/pkg'] == 'sync'
    assert result.stable_version['cat/pkg'] == r'stable'


def test_gather_settings_invalid_json_logs_and_skips(tmp_path: Path, mocker: MockerFixture) -> None:
    logger = mocker.patch('livecheck.settings.log')
    file_path = tmp_path / 'cat/pkg/livecheck.json'
    file_path.parent.mkdir(parents=True, exist_ok=True)
    file_path.write_text('{invalid json')
    result = gather_settings(tmp_path)
    logger.exception.assert_called()
    assert not result.custom_livechecks


def test_gather_settings_invalid_type_logs_error(tmp_path: Path, mocker: MockerFixture) -> None:
    logger = mocker.patch('livecheck.settings.log')
    data = {'type': 'unknown_type'}
    make_json_file(tmp_path, 'cat/pkg/livecheck.json', data)
    gather_settings(tmp_path)
    logger.error.assert_any_call('Unknown "type" in %s.', mocker.ANY)


def test_gather_settings_type_regex_missing_url_logs_error(tmp_path: Path,
                                                           mocker: MockerFixture) -> None:
    logger = mocker.patch('livecheck.settings.log')
    data = {'type': TYPE_REGEX, 'regex': 'v([0-9.]+)'}
    make_json_file(tmp_path, 'cat/pkg/livecheck.json', data)
    result = gather_settings(tmp_path)
    logger.error.assert_any_call('No "url" in %s.', mocker.ANY)
    assert 'cat/pkg' not in result.custom_livechecks


def test_gather_settings_type_regex_missing_regex_logs_error(tmp_path: Path,
                                                             mocker: MockerFixture) -> None:
    logger = mocker.patch('livecheck.settings.log')
    data = {'type': TYPE_REGEX, 'url': 'https://example.com'}
    make_json_file(tmp_path, 'cat/pkg/livecheck.json', data)
    result = gather_settings(tmp_path)
    logger.error.assert_any_call('No "regex" in %s.', mocker.ANY)
    assert 'cat/pkg' not in result.custom_livechecks


def test_gather_settings_type_repology_missing_package_logs_error(tmp_path: Path,
                                                                  mocker: MockerFixture) -> None:
    logger = mocker.patch('livecheck.settings.log')
    data = {'type': 'repology'}
    make_json_file(tmp_path, 'cat/pkg/livecheck.json', data)
    result = gather_settings(tmp_path)
    logger.error.assert_any_call('No "package" in %s.', mocker.ANY)
    assert 'cat/pkg' not in result.custom_livechecks


def test_gather_settings_type_directory_missing_url_logs_error(tmp_path: Path,
                                                               mocker: MockerFixture) -> None:
    logger = mocker.patch('livecheck.settings.log')
    data = {'type': TYPE_DIRECTORY}
    make_json_file(tmp_path, 'cat/pkg/livecheck.json', data)
    result = gather_settings(tmp_path)
    logger.error.assert_any_call('No "url" in %s.', mocker.ANY)
    assert 'cat/pkg' not in result.custom_livechecks


def test_gather_settings_type_changelog_missing_url_logs_error(tmp_path: Path,
                                                               mocker: MockerFixture) -> None:
    logger = mocker.patch('livecheck.settings.log')
    data = {'type': TYPE_CHANGELOG}
    make_json_file(tmp_path, 'cat/pkg/livecheck.json', data)
    result = gather_settings(tmp_path)
    logger.error.assert_any_call('No "url" in %s.', mocker.ANY)
    assert 'cat/pkg' not in result.custom_livechecks


def test_gather_settings_pattern_version_without_replace_version_logs_error(
        tmp_path: Path, mocker: MockerFixture) -> None:
    logger = mocker.patch('livecheck.settings.log')
    data = {
        'type': TYPE_REGEX,
        'url': 'https://example.com',
        'regex': 'v([0-9.]+)',
        'pattern_version': r'v(\d+)'  # 'replace_version' is missing
    }
    make_json_file(tmp_path, 'cat/pkg/livecheck.json', data)
    result = gather_settings(tmp_path)
    logger.error.assert_any_call('No "replace_version" in %s.', mocker.ANY)
    assert 'cat/pkg' not in result.regex_version


def test_gather_settings_replace_version_without_pattern_version_logs_error(
        tmp_path: Path, mocker: MockerFixture) -> None:
    logger = mocker.patch('livecheck.settings.log')
    data = {
        'type': TYPE_REGEX,
        'url': 'https://example.com',
        'regex': 'v([0-9.]+)',
        'replace_version': r'\1'  # 'pattern_version' is missing
    }
    make_json_file(tmp_path, 'cat/pkg/livecheck.json', data)
    result = gather_settings(tmp_path)
    logger.error.assert_any_call('No "pattern_version" in %s.', mocker.ANY)
    assert 'cat/pkg' not in result.regex_version


def test_gather_settings_invalid_restrict_version_value_logs_error(tmp_path: Path,
                                                                   mocker: MockerFixture) -> None:
    logger = mocker.patch('livecheck.settings.log')
    data = {
        'type': TYPE_REGEX,
        'url': 'https://example.com',
        'regex': 'v([0-9.]+)',
        'restrict_version': 'invalid_value'
    }
    make_json_file(tmp_path, 'cat/pkg/livecheck.json', data)
    result = gather_settings(tmp_path)
    logger.error.assert_any_call('Invalid "restrict_version" in %s.', mocker.ANY)
    assert 'cat/pkg' not in result.restrict_version


def test_gather_settings_type_repology_with_package(tmp_path: Path, mocker: MockerFixture) -> None:
    logger = mocker.patch('livecheck.settings.log')
    data = {'type': 'repology', 'package': 'repology-pkg'}
    make_json_file(tmp_path, 'cat/pkg/livecheck.json', data)
    result = gather_settings(tmp_path)
    logger.error.assert_not_called()
    assert 'cat/pkg' in result.custom_livechecks
    assert result.custom_livechecks['cat/pkg'] == ('repology-pkg', '')
    assert result.type_packages['cat/pkg'] == 'repology'


def test_gather_settings_yarn_base_package_without_yarn_packages(tmp_path: Path,
                                                                 mocker: MockerFixture) -> None:
    logger = mocker.patch('livecheck.settings.log')
    data = {
        'type': TYPE_REGEX,
        'url': 'https://example.com',
        'regex': 'v([0-9.]+)',
        'yarn_base_package': 'foo'
        # 'yarn_packages' is intentionally omitted
    }
    make_json_file(tmp_path, 'cat/pkg/livecheck.json', data)
    result = gather_settings(tmp_path)
    assert result.yarn_base_packages['cat/pkg'] == 'foo'
    assert 'cat/pkg' not in result.yarn_packages
    logger.error.assert_not_called()


def test_gather_settings_gomodule_without_gomodule_path(tmp_path: Path,
                                                        mocker: MockerFixture) -> None:
    logger = mocker.patch('livecheck.settings.log')
    data = {
        'type': TYPE_DIRECTORY,
        'url': 'https://example.com/dir',
        'gomodule': True
        # 'gomodule_path' is intentionally omitted
    }
    make_json_file(tmp_path, 'cat/pkg/livecheck.json', data)
    result = gather_settings(tmp_path)
    assert result.gomodule_packages['cat/pkg'] is True
    # Should default to empty string if gomodule_path is missing
    assert not result.gomodule_path['cat/pkg']
    assert 'cat/pkg' not in result.gomodule_ignore_errors
    logger.error.assert_not_called()


def test_gather_settings_nodejs_without_nodejs_path(tmp_path: Path, mocker: MockerFixture) -> None:
    logger = mocker.patch('livecheck.settings.log')
    data = {
        'type': TYPE_DIRECTORY,
        'url': 'https://example.com/dir',
        'nodejs': True
        # 'nodejs_path' and 'nodejs_package_manager' are intentionally omitted
    }
    make_json_file(tmp_path, 'cat/pkg/livecheck.json', data)
    result = gather_settings(tmp_path)
    assert result.nodejs_packages['cat/pkg'] is True
    # Should default to empty string if nodejs_path is missing
    assert not result.nodejs_path['cat/pkg']
    assert 'cat/pkg' not in result.nodejs_package_managers
    assert 'cat/pkg' not in result.nodejs_omit_dev
    logger.error.assert_not_called()


def test_gather_settings_invalid_nodejs_package_manager(tmp_path: Path,
                                                        mocker: MockerFixture) -> None:
    logger = mocker.patch('livecheck.settings.log')
    data = {
        'type': TYPE_DIRECTORY,
        'url': 'https://example.com/dir',
        'nodejs': True,
        'nodejs_package_manager': 'invalid'
    }
    make_json_file(tmp_path, 'cat/pkg/livecheck.json', data)
    result = gather_settings(tmp_path)
    assert result.nodejs_packages['cat/pkg'] is True
    assert 'cat/pkg' not in result.nodejs_package_managers
    logger.error.assert_any_call('Invalid "nodejs_package_manager" in %s.', mocker.ANY)


@pytest.mark.parametrize(('nodejs_path', 'expected_path', 'expected_workspaces'),
                         [('/app', '/app', None), (['/app'], '/app', ()),
                          (['', 'mobile'], '', ('mobile',))])
def test_gather_settings_nodejs_path(tmp_path: Path, mocker: MockerFixture, nodejs_path: object,
                                     expected_path: str,
                                     expected_workspaces: tuple[str, ...] | None) -> None:
    logger = mocker.patch('livecheck.settings.log')
    data = {
        'type': TYPE_DIRECTORY,
        'url': 'https://example.com/dir',
        'nodejs': True,
        'nodejs_path': nodejs_path
    }
    make_json_file(tmp_path, 'cat/pkg/livecheck.json', data)
    result = gather_settings(tmp_path)
    assert result.nodejs_path['cat/pkg'] == expected_path
    assert result.nodejs_workspaces.get('cat/pkg') == expected_workspaces
    logger.error.assert_not_called()


@pytest.mark.parametrize(
    'nodejs_path',
    [None, True, [], [1], ['', 1], ['', ''], ['', '/abs'], ['', '../other'], ['', 'mobile/../web']])
def test_gather_settings_invalid_nodejs_path(tmp_path: Path, mocker: MockerFixture,
                                             nodejs_path: object) -> None:
    logger = mocker.patch('livecheck.settings.log')
    data = {
        'type': TYPE_DIRECTORY,
        'url': 'https://example.com/dir',
        'nodejs': True,
        'nodejs_path': nodejs_path
    }
    make_json_file(tmp_path, 'cat/pkg/livecheck.json', data)
    result = gather_settings(tmp_path)
    assert not result.nodejs_path['cat/pkg']
    assert 'cat/pkg' not in result.nodejs_workspaces
    logger.error.assert_any_call('Invalid "nodejs_path" in %s.', mocker.ANY)


def test_gather_settings_composer_with_gomodule(tmp_path: Path, mocker: MockerFixture) -> None:
    logger = mocker.patch('livecheck.settings.log')
    make_json_file(tmp_path, 'cat/pkg/livecheck.json', {'composer': True, 'gomodule': True})
    result = gather_settings(tmp_path)
    assert 'cat/pkg' in result.no_auto_update
    logger.error.assert_called_once_with('"composer" and "gomodule" cannot be combined in %s.',
                                         mocker.ANY)


def test_gather_settings_archive_mode_without_nodejs(tmp_path: Path) -> None:
    data = {
        'type': TYPE_DIRECTORY,
        'url': 'https://example.com/dir',
        'gomodule': True,
        'archive_mode': 'lockfile'
    }
    make_json_file(tmp_path, 'cat/pkg/livecheck.json', data)
    result = gather_settings(tmp_path)
    assert result.archive_modes['cat/pkg'] == 'lockfile'


def test_gather_settings_invalid_archive_mode(tmp_path: Path, mocker: MockerFixture) -> None:
    logger = mocker.patch('livecheck.settings.log')
    data = {
        'type': TYPE_DIRECTORY,
        'url': 'https://example.com/dir',
        'nodejs': True,
        'archive_mode': 'digest'
    }
    make_json_file(tmp_path, 'cat/pkg/livecheck.json', data)
    result = gather_settings(tmp_path)
    assert 'cat/pkg' not in result.archive_modes
    logger.error.assert_any_call('Invalid "archive_mode" in %s.', mocker.ANY)


def test_gather_settings_composer_without_composer_path(tmp_path: Path,
                                                        mocker: MockerFixture) -> None:
    logger = mocker.patch('livecheck.settings.log')
    data = {
        'type': TYPE_DIRECTORY,
        'url': 'https://example.com/dir',
        'composer': True
        # 'composer_path' is intentionally omitted
    }
    make_json_file(tmp_path, 'cat/pkg/livecheck.json', data)
    result = gather_settings(tmp_path)
    assert result.composer_packages['cat/pkg'] is True
    # Should default to empty string if composer_path is missing
    assert not result.composer_path['cat/pkg']
    logger.error.assert_not_called()


def test_gather_settings_crates_without_crates_path(tmp_path: Path, mocker: MockerFixture) -> None:
    logger = mocker.patch('livecheck.settings.log')
    data = {'type': TYPE_DIRECTORY, 'url': 'https://example.com/dir', 'crates': True}
    make_json_file(tmp_path, 'cat/pkg/livecheck.json', data)
    result = gather_settings(tmp_path)
    assert result.crates_packages['cat/pkg'] is True
    assert not result.crates_path['cat/pkg']
    assert result.crates_mode['cat/pkg'] == 'archive'
    logger.error.assert_not_called()


@pytest.mark.parametrize('mode', ['archive', 'native'])
def test_gather_settings_crates_mode(tmp_path: Path, mode: str) -> None:
    make_json_file(tmp_path, 'cat/pkg/livecheck.json', {'crates': True, 'crates_mode': mode})
    result = gather_settings(tmp_path)
    assert result.crates_packages['cat/pkg'] is True
    assert result.crates_mode['cat/pkg'] == mode


@pytest.mark.parametrize('mode', ['invalid', '', None, False, 1, []])
def test_gather_settings_invalid_crates_mode(tmp_path: Path, mode: object) -> None:
    make_json_file(tmp_path, 'cat/pkg/livecheck.json', {'crates': True, 'crates_mode': mode})
    with pytest.raises(ValueError, match='Invalid crates_mode'):
        gather_settings(tmp_path)


def test_gather_settings_composer_key_without_type(tmp_path: Path, mocker: MockerFixture) -> None:
    logger = mocker.patch('livecheck.settings.log')
    data = {
        # 'type' is intentionally omitted
        'composer': True,
        'composer_path': 'composer/path'
    }
    file_path = tmp_path / 'cat/pkg/livecheck.json'
    file_path.parent.mkdir(parents=True, exist_ok=True)
    file_path.write_text(json.dumps(data))
    result = gather_settings(tmp_path)
    # Should still parse composer fields even if 'type' is None
    assert result.composer_packages['cat/pkg'] is True
    assert result.composer_path['cat/pkg'] == 'composer/path'
    logger.error.assert_not_called()


def test_gather_settings_composer_key_without_type_and_path(tmp_path: Path,
                                                            mocker: MockerFixture) -> None:
    logger = mocker.patch('livecheck.settings.log')
    data = {
        # 'type' is intentionally omitted
        'composer': True
        # 'composer_path' is omitted
    }
    file_path = tmp_path / 'cat/pkg/livecheck.json'
    file_path.parent.mkdir(parents=True, exist_ok=True)
    file_path.write_text(json.dumps(data))
    result = gather_settings(tmp_path)
    # Should still parse composer field and default composer_path to ''
    assert result.composer_packages['cat/pkg'] is True
    assert not result.composer_path['cat/pkg']
    logger.error.assert_not_called()


def test_gather_settings_maven_without_maven_path(tmp_path: Path, mocker: MockerFixture) -> None:
    logger = mocker.patch('livecheck.settings.log')
    data = {
        'type': TYPE_DIRECTORY,
        'url': 'https://example.com/dir',
        'maven': True
        # 'maven_path' is intentionally omitted
    }
    make_json_file(tmp_path, 'cat/pkg/livecheck.json', data)
    result = gather_settings(tmp_path)
    assert result.maven_packages['cat/pkg'] is True
    # Should default to empty string if maven_path is missing
    assert not result.maven_path['cat/pkg']
    logger.error.assert_not_called()


def test_gather_settings_maven_key_without_type(tmp_path: Path, mocker: MockerFixture) -> None:
    logger = mocker.patch('livecheck.settings.log')
    data = {
        # 'type' is intentionally omitted
        'maven': True,
        'maven_path': 'maven/path'
    }
    file_path = tmp_path / 'cat/pkg/livecheck.json'
    file_path.parent.mkdir(parents=True, exist_ok=True)
    file_path.write_text(json.dumps(data))
    result = gather_settings(tmp_path)
    # Should still parse maven fields even if 'type' is None
    assert result.maven_packages['cat/pkg'] is True
    assert result.maven_path['cat/pkg'] == 'maven/path'
    logger.error.assert_not_called()


def test_gather_settings_maven_key_without_type_and_path(tmp_path: Path,
                                                         mocker: MockerFixture) -> None:
    logger = mocker.patch('livecheck.settings.log')
    data = {
        # 'type' is intentionally omitted
        'maven': True
        # 'maven_path' is omitted
    }
    file_path = tmp_path / 'cat/pkg/livecheck.json'
    file_path.parent.mkdir(parents=True, exist_ok=True)
    file_path.write_text(json.dumps(data))
    result = gather_settings(tmp_path)
    # Should still parse maven field and default maven_path to ''
    assert result.maven_packages['cat/pkg'] is True
    assert not result.maven_path['cat/pkg']
    logger.error.assert_not_called()


def test_check_instance_bool_type_logs_error_on_wrong_type(mocker: MockerFixture) -> None:
    logger = mocker.patch('livecheck.settings.log')
    check_instance('not_bool', 'key', 'bool', 'file')
    logger.error.assert_called_with('value "%s" in key "%s" is not of type "%s" in file "%s.',
                                    'not_bool', 'key', 'bool', 'file')


def test_check_instance_int_type_accepts_int(mocker: MockerFixture) -> None:
    logger = mocker.patch('livecheck.settings.log')
    check_instance(42, 'key', 'int', 'file')
    logger.error.assert_not_called()


def test_check_instance_string_type_accepts_string(mocker: MockerFixture) -> None:
    logger = mocker.patch('livecheck.settings.log')
    check_instance('hello', 'key', 'string', 'file')
    logger.error.assert_not_called()


def test_check_instance_none_type_accepts_none(mocker: MockerFixture) -> None:
    logger = mocker.patch('livecheck.settings.log')
    check_instance(None, 'key', 'none', 'file')
    logger.error.assert_not_called()


def test_check_instance_list_type_accepts_list(mocker: MockerFixture) -> None:
    logger = mocker.patch('livecheck.settings.log')
    check_instance(['a', 'b'], 'key', 'list', 'file')
    logger.error.assert_not_called()


def test_check_instance_url_type_accepts_valid_url(mocker: MockerFixture) -> None:
    logger = mocker.patch('livecheck.settings.log')
    check_instance('https://example.com', 'key', 'url', 'file')
    logger.error.assert_not_called()


def test_check_instance_url_type_logs_error_on_invalid_url(mocker: MockerFixture) -> None:
    logger = mocker.patch('livecheck.settings.log')
    check_instance('not_a_url', 'key', 'url', 'file')
    logger.error.assert_called_with('value "%s" in key "%s" is not of type "%s" in file "%s.',
                                    'not_a_url', 'key', 'url', 'file')


def test_check_instance_regex_type_accepts_valid_regex(mocker: MockerFixture) -> None:
    logger = mocker.patch('livecheck.settings.log')
    check_instance(r'\d+', 'key', 'regex', 'file')
    logger.error.assert_not_called()


def test_check_instance_regex_type_logs_error_on_invalid_regex(mocker: MockerFixture) -> None:
    logger = mocker.patch('livecheck.settings.log')
    check_instance(r'[unclosed', 'key', 'regex', 'file')
    logger.error.assert_called_with('value "%s" in key "%s" is not of type "%s" in file "%s.',
                                    r'[unclosed', 'key', 'regex', 'file')


def test_check_instance_specific_value_logs_error_on_mismatch(mocker: MockerFixture) -> None:
    logger = mocker.patch('livecheck.settings.log')
    check_instance(True, 'key', 'bool', 'file', specific_value=False)
    logger.error.assert_called_with('Value "%s" in key "%s" is not equal to "%s" in file "%s".',
                                    True, 'key', False, 'file')


def test_check_instance_specific_value_no_error_on_match(mocker: MockerFixture) -> None:
    logger = mocker.patch('livecheck.settings.log')
    check_instance(5, 'key', 'int', 'file', specific_value=5)
    logger.error.assert_not_called()


def test_check_instance_bad_dtype(mocker: MockerFixture) -> None:
    logger = mocker.patch('livecheck.settings.log')
    check_instance(5, 'key', 'int2', 'file', specific_value=5)
    logger.error.assert_called_with('value "%s" in key "%s" is not of type "%s" in file "%s.', 5,
                                    'key', 'int2', 'file')


def test_check_instance_url_not_string(mocker: MockerFixture) -> None:
    logger = mocker.patch('livecheck.settings.log')
    check_instance(123, 'key', 'url', 'file')
    logger.error.assert_called_with('value "%s" in key "%s" is not of type "%s" in file "%s.', 123,
                                    'key', 'url', 'file')


def test_gather_settings_with_headers(tmp_path: Path) -> None:
    data = {
        'type': TYPE_REGEX,
        'url': 'https://example.com',
        'regex': 'v([0-9.]+)',
        'headers': {
            'Referer': 'https://example.com/ref',
            'User-Agent': 'test'
        }
    }
    make_json_file(tmp_path, 'cat/pkg/livecheck.json', data)
    result = gather_settings(tmp_path)
    assert 'cat/pkg' in result.request_headers
    assert result.request_headers['cat/pkg'] == {
        'Referer': 'https://example.com/ref',
        'User-Agent': 'test'
    }


def test_gather_settings_with_params(tmp_path: Path) -> None:
    data = {
        'type': TYPE_REGEX,
        'url': 'https://example.com',
        'regex': 'v([0-9.]+)',
        'params': {
            'file': 'security',
            'agree': 'Yes'
        }
    }
    make_json_file(tmp_path, 'cat/pkg/livecheck.json', data)
    result = gather_settings(tmp_path)
    assert 'cat/pkg' in result.request_params
    assert result.request_params['cat/pkg'] == {'file': 'security', 'agree': 'Yes'}


def test_gather_settings_with_method_post(tmp_path: Path) -> None:
    data = {
        'type': TYPE_REGEX,
        'url': 'https://example.com',
        'regex': 'v([0-9.]+)',
        'method': 'POST'
    }
    make_json_file(tmp_path, 'cat/pkg/livecheck.json', data)
    result = gather_settings(tmp_path)
    assert 'cat/pkg' in result.request_method
    assert result.request_method['cat/pkg'] == 'POST'


def test_gather_settings_with_method_lowercase(tmp_path: Path) -> None:
    data = {
        'type': TYPE_REGEX,
        'url': 'https://example.com',
        'regex': 'v([0-9.]+)',
        'method': 'post'
    }
    make_json_file(tmp_path, 'cat/pkg/livecheck.json', data)
    result = gather_settings(tmp_path)
    assert 'cat/pkg' in result.request_method
    assert result.request_method['cat/pkg'] == 'POST'


def test_gather_settings_with_invalid_method(tmp_path: Path, mocker: MockerFixture) -> None:
    logger = mocker.patch('livecheck.settings.log')
    data = {
        'type': TYPE_REGEX,
        'url': 'https://example.com',
        'regex': 'v([0-9.]+)',
        'method': 'INVALID'
    }
    make_json_file(tmp_path, 'cat/pkg/livecheck.json', data)
    result = gather_settings(tmp_path)
    assert 'cat/pkg' not in result.request_method
    logger.error.assert_any_call(
        'Invalid "method" in %s. Must be GET, POST, PUT, DELETE, PATCH, or HEAD.', mocker.ANY)


def test_gather_settings_with_data(tmp_path: Path) -> None:
    data = {
        'type': TYPE_REGEX,
        'url': 'https://example.com',
        'regex': 'v([0-9.]+)',
        'data': {
            'countryCode': '',
            'productName': 'test'
        }
    }
    make_json_file(tmp_path, 'cat/pkg/livecheck.json', data)
    result = gather_settings(tmp_path)
    assert 'cat/pkg' in result.request_data
    assert result.request_data['cat/pkg'] == {'countryCode': '', 'productName': 'test'}


def test_gather_settings_with_multiline(tmp_path: Path) -> None:
    data = {
        'type': TYPE_REGEX,
        'url': 'https://example.com',
        'regex': 'v([0-9.]+)',
        'multiline': True
    }
    make_json_file(tmp_path, 'cat/pkg/livecheck.json', data)
    result = gather_settings(tmp_path)
    assert 'cat/pkg' in result.regex_multiline
    assert result.regex_multiline['cat/pkg'] is True


def test_gather_settings_with_multiline_false(tmp_path: Path) -> None:
    data = {
        'type': TYPE_REGEX,
        'url': 'https://example.com',
        'regex': 'v([0-9.]+)',
        'multiline': False
    }
    make_json_file(tmp_path, 'cat/pkg/livecheck.json', data)
    result = gather_settings(tmp_path)
    assert 'cat/pkg' in result.regex_multiline
    assert result.regex_multiline['cat/pkg'] is False


def test_gather_settings_with_checksum_type_and_url(tmp_path: Path) -> None:
    data = {'type': 'checksum', 'url': 'https://example.com/file.tar.gz'}
    make_json_file(tmp_path, 'cat/pkg/livecheck.json', data)
    result = gather_settings(tmp_path)
    assert 'cat/pkg' in result.custom_livechecks
    assert result.custom_livechecks['cat/pkg'] == ('https://example.com/file.tar.gz', '')
    assert result.type_packages['cat/pkg'] == 'checksum'


def test_gather_settings_with_checksum_type_no_url(tmp_path: Path) -> None:
    data = {'type': 'checksum'}
    make_json_file(tmp_path, 'cat/pkg/livecheck.json', data)
    result = gather_settings(tmp_path)
    assert 'cat/pkg' not in result.custom_livechecks
    assert result.type_packages['cat/pkg'] == 'checksum'


def test_gather_settings_with_location_checksum_type(tmp_path: Path) -> None:
    data = {'type': 'location+hash-check', 'url': 'https://example.com/redirect'}
    make_json_file(tmp_path, 'cat/pkg/livecheck.json', data)
    result = gather_settings(tmp_path)
    assert 'cat/pkg' in result.custom_livechecks
    assert result.custom_livechecks['cat/pkg'] == ('https://example.com/redirect', '')
    assert result.type_packages['cat/pkg'] == 'location+hash-check'


def test_check_instance_dict_type_accepts_dict(mocker: MockerFixture) -> None:
    logger = mocker.patch('livecheck.settings.log')
    check_instance({'key': 'value'}, 'key', 'dict', 'file')
    logger.error.assert_not_called()


def test_check_instance_dict_type_logs_error_on_wrong_type(mocker: MockerFixture) -> None:
    logger = mocker.patch('livecheck.settings.log')
    check_instance('not_dict', 'key', 'dict', 'file')
    logger.error.assert_called_with('value "%s" in key "%s" is not of type "%s" in file "%s.',
                                    'not_dict', 'key', 'dict', 'file')


def test_gather_settings_type_location_checksum_missing_url_logs_error(
        tmp_path: Path, mocker: MockerFixture) -> None:
    logger = mocker.patch('livecheck.settings.log')
    data = {'type': 'location+hash-check'}
    make_json_file(tmp_path, 'cat/pkg/livecheck.json', data)
    result = gather_settings(tmp_path)
    logger.error.assert_any_call('No "url" in %s.', mocker.ANY)
    assert 'cat/pkg' not in result.custom_livechecks
