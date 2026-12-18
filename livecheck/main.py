"""Main command."""
from __future__ import annotations

from copy import copy
from itertools import starmap
from os import chdir
from pathlib import Path
from re import Match
from shutil import which
from string import Template
from typing import TYPE_CHECKING
from urllib.parse import urlparse
import asyncio
import logging
import os
import re
import sys

from anyio import Path as AnyioPath
from bascom import setup_logging
from defusedxml import ElementTree as ET  # ruff:ignore[camel-case-imported-as-acronym]
import click

from .constants import PACKAGE_MANAGERS, SUBMODULES, TAG_NAME_FUNCTIONS
from .settings import (
    TYPE_CHANGELOG,
    TYPE_CHECKSUM,
    TYPE_COMMIT,
    TYPE_DAVINCI,
    TYPE_DIRECTORY,
    TYPE_IDA_FREE,
    TYPE_LOCATION_CHECKSUM,
    TYPE_METADATA,
    TYPE_NONE,
    TYPE_REGEX,
    TYPE_REPOLOGY,
    LivecheckSettings,
    gather_settings,
)
from .special.bitbucket import (
    BITBUCKET_METADATA,
    get_latest_bitbucket,
    get_latest_bitbucket_metadata,
    is_bitbucket,
)
from .special.changelog import get_latest_changelog_package
from .special.checksum import (
    get_latest_checksum_package,
    get_latest_location_checksum_package,
    update_checksum_metadata,
)
from .special.composer import (
    check_composer_requirements,
    remove_composer_url,
    update_composer_ebuild,
)
from .special.crates import (
    check_crates_requirements,
    remove_crates_url,
    remove_native_crates,
    update_crates_ebuild,
    update_native_crates_ebuild,
)
from .special.davinci import get_latest_davinci_package
from .special.directory import get_latest_directory_package
from .special.dotnet import (
    check_dotnet_requirements,
    remove_dotnet_url,
    update_dotnet_archive_ebuild,
    update_dotnet_ebuild,
)
from .special.gist import get_latest_gist_package, is_gist
from .special.github import (
    GITHUB_METADATA,
    get_github_branch_for_commit,
    get_latest_github,
    get_latest_github_metadata,
    is_github,
    is_github_release_url,
)
from .special.gitlab import (
    GITLAB_METADATA,
    get_latest_gitlab,
    get_latest_gitlab_metadata,
    is_gitlab,
)
from .special.golang import update_go_ebuild
from .special.gomodule import (
    check_gomodule_requirements,
    remove_gomodule_url,
    update_gomodule_ebuild,
)
from .special.ida_free import get_latest_ida_free_package
from .special.jetbrains import get_latest_jetbrains_package, is_jetbrains, update_jetbrains_ebuild
from .special.maven import check_maven_requirements, remove_maven_url, update_maven_ebuild
from .special.metacpan import (
    METACPAN_METADATA,
    get_latest_metacpan_metadata,
    get_latest_metacpan_package,
    is_metacpan,
)
from .special.nodejs import check_nodejs_requirements, remove_nodejs_url, update_nodejs_ebuild
from .special.nuget import (
    NUGET_METADATA,
    get_latest_nuget_metadata,
    get_latest_nuget_package,
    is_nuget,
)
from .special.package import get_latest_package, is_package
from .special.pecl import PECL_METADATA, get_latest_pecl_metadata, get_latest_pecl_package, is_pecl
from .special.pypi import PYPI_METADATA, get_latest_pypi_metadata, get_latest_pypi_package, is_pypi
from .special.regex import get_latest_regex_package
from .special.repology import get_latest_repology
from .special.rubygems import (
    RUBYGEMS_METADATA,
    get_latest_rubygems_metadata,
    get_latest_rubygems_package,
    is_rubygems,
)
from .special.sourceforge import (
    SOURCEFORGE_METADATA,
    get_latest_sourceforge_metadata,
    get_latest_sourceforge_package,
    is_sourceforge,
)
from .special.sourcehut import (
    SOURCEHUT_METADATA,
    get_latest_sourcehut,
    get_latest_sourcehut_metadata,
    is_sourcehut,
)
from .special.utils import (
    compute_vendor_archive_name,
    get_archive_digest,
    manifest_distfiles,
    replace_archive_digest,
)
from .special.yarn import check_yarn_requirements, update_yarn_ebuild
from .utils import check_program, close_sessions, extract_sha, get_content, init_sessions, is_sha
from .utils.portage import (
    catpkg_catpkgsplit,
    catpkgsplit2,
    compare_versions,
    digest_ebuild,
    get_aux,
    get_fetch_map,
    get_highest_matches,
    get_repository_catpkgs,
    get_repository_root_if_inside,
    get_src_uris,
    remove_leading_zeros,
)
from .utils.requests import get_request_failure_count

if TYPE_CHECKING:
    from collections.abc import Callable, Collection, Iterable, Mapping, Sequence

    from .typing import PropTuple

log = logging.getLogger(__name__)

__all__ = ('STALL_REPORT_INTERVAL', 'HookError', 'UpdateError', 'main')

_EAPI_ASSIGNMENT = re.compile(r'^EAPI=["\']?(\d+)', re.MULTILINE)
_EGIT_BRANCH_ASSIGNMENT = re.compile(r'^EGIT_BRANCH=(["\'])?(.*)\1')
_EGIT_COMMIT_ASSIGNMENT = re.compile(r'^EGIT_COMMIT=["\']?([a-f0-9]{40})', re.MULTILINE)
_ARCHIVE_URL = re.compile(r'/(?:-/)?(?:archive|tarball|zipball|releases/download|get)/')
_EGIT_REPO_URI_ASSIGNMENT = re.compile(r'^EGIT_REPO_URI=(["\'])?(.*)\1')
_LEADING_NUMERIC = re.compile(r'\d+(?:\.\d+)*')
_REVISION_SUFFIX = re.compile(r'-r\d+$')
_VER_CUT = re.compile(r'\$\(ver_cut ([1-9]\d*(?:-\d*)?)\)')
_VER_CUT_MIN_EAPI = 7
_VERSION_COMPONENT = re.compile(r'([^A-Za-z0-9]*)([A-Za-z]+|\d+)')
_PATCH_SUFFIXES = tuple(f'{extension}{compression}' for extension in ('.diff', '.patch')
                        for compression in ('', '.bz2', '.gz', '.xz', '.zst'))
_SKIPPED_SRC_URI_SUFFIXES = ('-crates.tar.xz', '-mvn.tar.xz', '-node_modules.tar.xz',
                             '-nuget.tar.xz', '-patches.tar.bz2', '-patches.tar.gz',
                             '-patches.tar.xz', '-vendor.tar.xz', '.asc', '.md5', '.sha1',
                             '.sha256', '.sha512', '.sig', '.sum', *_PATCH_SUFFIXES)


class HookError(RuntimeError):
    """Raised when a hook script exits with a non-zero status."""


class UpdateError(RuntimeError):
    """Raised when an automatic update is abandoned after its cause is logged."""


def _resolved_executable(name: str) -> str:
    """
    Resolve an executable name to an absolute path from ``PATH``.

    Parameters
    ----------
    name : str
        Executable basename (for example ``git``).

    Returns
    -------
    str
        Absolute path to the executable.

    Raises
    ------
    FileNotFoundError
        If the executable is not found in ``PATH``.
    """
    path = which(name)
    if path is None:
        msg = f'{name!r} not found in PATH'
        raise FileNotFoundError(msg)
    return path


async def process_submodules(pkg_name: str, ref: str, contents: str, repo_uri: str) -> str:
    """
    Process submodules in the ebuild contents.

    Parameters
    ----------
    pkg_name : str
        Package name.
    ref : str
        Git reference for API requests.
    contents : str
        Ebuild file contents.
    repo_uri : str
        Upstream repository URI.

    Returns
    -------
    str
        Ebuild contents with submodule SHAs updated where applicable.
    """
    if pkg_name not in SUBMODULES:
        return contents
    offset_a, offset_b = ((1, 3) if 'api.github.com/repos/' in repo_uri else (0, 2))
    repo_root = '/'.join([x for x in urlparse(repo_uri).path.split('/') if x][offset_a:offset_b])
    ebuild_lines = contents.splitlines(keepends=True)

    async def _fetch_one(item: object) -> tuple[str, str] | None:
        name = item
        if isinstance(item, tuple) and len(item) == 3:  # ruff:ignore[magic-value-comparison]
            nested_path, grep_for_var, parent_path = item
            grep_for = f'{grep_for_var}="'
            parent_r = await get_content(f'https://api.github.com/repos/{repo_root}/contents/'
                                         f'{parent_path}?ref={ref}')
            if not parent_r.ok:
                return None
            parent_data = parent_r.json()
            parent_sha = parent_data['sha']
            parent_git_url = parent_data.get('submodule_git_url', '')
            if not parent_git_url:
                return None
            parent_repo = '/'.join(
                [x for x in urlparse(parent_git_url).path.removesuffix('.git').split('/') if x][:2])
            r = await get_content(f'https://api.github.com/repos/{parent_repo}/contents/'
                                  f'{nested_path}?ref={parent_sha}')
        elif isinstance(item, tuple):
            grep_for = f'{item[1]}="'
            name = item[0]
            r = await get_content(f'https://api.github.com/repos/{repo_root}/contents/{name}'
                                  f'?ref={ref}')
        else:
            name = str(item)
            grep_for = f'{Path(name).name.upper().replace("-", "_")}_SHA="'
            r = await get_content(f'https://api.github.com/repos/{repo_root}/contents/{name}'
                                  f'?ref={ref}')
        if not r.ok:
            return None
        remote_sha = r.json()['sha']
        for line in ebuild_lines:
            if (line.startswith(grep_for)
                    and (local_sha := line.split('=')[1].replace('"', '').strip()) != remote_sha):
                return local_sha, remote_sha
        return None

    results = await asyncio.gather(*(_fetch_one(item) for item in SUBMODULES[pkg_name]))
    for result in results:
        if result:
            local_sha, remote_sha = result
            contents = contents.replace(local_sha, remote_sha)
    return contents


def log_unhandled_pkg(ebuild: str, src_uri: str) -> None:  # pragma: no cover
    """Log unhandled package name and ``SRC_URI`` at :py:ref:`logging.DEBUG` level."""
    log.debug('Unhandled: %s, SRC_URI: %s', ebuild, src_uri)


async def parse_url(src_uri: str, ebuild: str, settings: LivecheckSettings, *,
                    force_sha: bool) -> tuple[str, str, str, str]:
    """
    Parse a URL and return the last version, top hash, hash date, and URL.

    Parameters
    ----------
    src_uri : str
        Source URI to parse.
    ebuild : str
        Ebuild atom string for context.
    settings : LivecheckSettings
        Livecheck settings.
    force_sha : bool
        Whether to retain commit hashes when not required.

    Returns
    -------
    tuple[str, str, str, str]
        Last version, top hash, hash date, and resolved URL.
    """
    parsed_uri = urlparse(src_uri)
    last_version = top_hash = hash_date = ''
    url = src_uri

    if not parsed_uri.hostname:
        return last_version, top_hash, hash_date, url

    log.debug('Parsed URI: %s', parsed_uri)
    if is_gist(src_uri):
        log.debug('Matched handler: gist for %s.', ebuild)
        top_hash, hash_date = await get_latest_gist_package(src_uri)
    elif is_github(src_uri):
        log.debug('Matched handler: github for %s.', ebuild)
        last_version, top_hash, hash_date = await get_latest_github(src_uri,
                                                                    ebuild,
                                                                    settings,
                                                                    force_sha=force_sha)
    elif is_sourcehut(src_uri):
        log.debug('Matched handler: sourcehut for %s.', ebuild)
        last_version, top_hash, hash_date = await get_latest_sourcehut(src_uri, ebuild, settings)
    elif is_pypi(src_uri):
        log.debug('Matched handler: pypi for %s.', ebuild)
        last_version, url = await get_latest_pypi_package(src_uri, ebuild, settings)
    elif is_nuget(src_uri):
        log.debug('Matched handler: nuget for %s.', ebuild)
        last_version, url = await get_latest_nuget_package(src_uri, ebuild, settings)
    elif is_jetbrains(src_uri):
        log.debug('Matched handler: jetbrains for %s.', ebuild)
        last_version = await get_latest_jetbrains_package(ebuild, settings)
    elif is_gitlab(src_uri):
        log.debug('Matched handler: gitlab for %s.', ebuild)
        last_version, top_hash, hash_date = await get_latest_gitlab(src_uri,
                                                                    ebuild,
                                                                    settings,
                                                                    force_sha=force_sha)
    elif is_package(src_uri):
        log.debug('Matched handler: package for %s.', ebuild)
        last_version = await get_latest_package(src_uri, ebuild, settings)
    elif is_pecl(src_uri):
        log.debug('Matched handler: pecl for %s.', ebuild)
        last_version = await get_latest_pecl_package(ebuild, settings, src_uri)
    elif is_metacpan(src_uri):
        log.debug('Matched handler: metacpan for %s.', ebuild)
        last_version = await get_latest_metacpan_package(src_uri, ebuild, settings)
    elif is_rubygems(src_uri):
        log.debug('Matched handler: rubygems for %s.', ebuild)
        last_version = await get_latest_rubygems_package(ebuild, settings)
    elif is_sourceforge(src_uri):
        log.debug('Matched handler: sourceforge for %s.', ebuild)
        last_version = await get_latest_sourceforge_package(src_uri, ebuild, settings)
    elif is_bitbucket(src_uri):
        log.debug('Matched handler: bitbucket for %s.', ebuild)
        last_version, top_hash, hash_date = await get_latest_bitbucket(src_uri,
                                                                       ebuild,
                                                                       settings,
                                                                       force_sha=force_sha)
    else:
        log_unhandled_pkg(ebuild, src_uri)

    return last_version, top_hash, hash_date, url


async def parse_metadata(repo_root: str, ebuild: str,
                         settings: LivecheckSettings) -> tuple[str, str, str, str]:
    """
    Parse ``metadata.xml`` for upstream information.

    Parameters
    ----------
    repo_root : str
        Repository root path.
    ebuild : str
        Ebuild atom string for context.
    settings : LivecheckSettings
        Livecheck settings.

    Returns
    -------
    tuple[str, str, str, str]
        Last version, top hash, hash date, and URL from metadata remotes.
    """
    catpkg, _, _, _ = catpkg_catpkgsplit(ebuild)
    metadata_file = Path(repo_root) / catpkg / 'metadata.xml'
    if not metadata_file.exists():
        return '', '', '', ''
    try:
        root = ET.parse(metadata_file).getroot()
    except ET.ParseError:
        log.exception('Error parsing %s.', metadata_file)
        return '', '', '', ''
    if root is None:
        return '', '', '', ''
    for upstream in root.findall('upstream'):
        for subelem in upstream:
            last_version = top_hash = hash_date = url = ''
            if subelem.tag == 'remote-id':
                if not (remote := subelem.text.strip() if subelem.text else ''):
                    continue
                type_ = subelem.attrib['type']
                if GITHUB_METADATA in type_:
                    last_version, top_hash = await get_latest_github_metadata(
                        remote, ebuild, settings)
                    url = f'https://github.com/{remote}'
                if BITBUCKET_METADATA in type_:
                    last_version, top_hash = await get_latest_bitbucket_metadata(
                        remote, ebuild, settings)
                    url = f'https://bitbucket.org/{remote}'
                if GITLAB_METADATA in type_:
                    last_version, top_hash = await get_latest_gitlab_metadata(
                        remote, type_, ebuild, settings)
                if SOURCEHUT_METADATA in type_:
                    last_version = await get_latest_sourcehut_metadata(remote, ebuild, settings)
                if METACPAN_METADATA in type_:
                    last_version = await get_latest_metacpan_metadata(remote, ebuild, settings)
                if PECL_METADATA in type_:
                    last_version = await get_latest_pecl_metadata(remote, ebuild, settings)
                if RUBYGEMS_METADATA in type_:
                    last_version = await get_latest_rubygems_metadata(remote, ebuild, settings)
                if SOURCEFORGE_METADATA in type_:
                    last_version = await get_latest_sourceforge_metadata(remote, ebuild, settings)
                if PYPI_METADATA in type_:
                    last_version, url = await get_latest_pypi_metadata(remote, ebuild, settings)
                if NUGET_METADATA in type_:
                    last_version, url = await get_latest_nuget_metadata(remote, ebuild, settings)
                if last_version or top_hash:
                    return last_version, top_hash, hash_date, url
    return '', '', '', ''


def extract_restrict_version(cp: str) -> tuple[str, str]:
    """
    Extract the restrict version from a package string.

    Parameters
    ----------
    cp : str
        Category-package string, optionally with slot and restrict syntax.

    Returns
    -------
    tuple[str, str]
        Cleaned package-version string and slot, or the original string and an empty slot.
    """
    if match := re.match(r'(.*?):(.*):-(.*)', cp):
        package, slot, version = match.groups()
        cleaned_string = f'{package}-{version}'
        return cleaned_string, slot
    return cp, ''


async def _check_one_package(  # ruff:ignore[complex-structure, too-many-branches, too-many-locals]
        match_: str, settings: LivecheckSettings, repo_root: Path,
        exclude: Sequence[str]) -> PropTuple | None:
    """
    Check a single package for an upstream update.

    Parameters
    ----------
    match_ : str
        Package atom in ``cat/pkg-version`` form, optionally suffixed with a
        ``:slot:`` restriction.
    settings : LivecheckSettings
        Shared livecheck configuration. **Mutated**: when the ebuild defines
        ``EGIT_REPO_URI`` with a branch, ``settings.branches[catpkg]`` is set
        to that branch so downstream lookups (for example commit/tag fetches)
        target the same ref. The mutation persists across packages.
    repo_root : :py:class:`~pathlib.Path`
        Repository root containing the package.
    exclude : Sequence[str]
        ``catpkg`` names or bare package names to skip.

    Returns
    -------
    PropTuple | None
        Tuple describing the discovered update, or ``None`` if the package
        should be ignored or no update is available.
    """
    match, restrict_version_process = extract_restrict_version(match_)
    if restrict_version_process:
        settings = copy(settings)
        settings.restrict_version_process = restrict_version_process
    catpkg, cat, pkg, ebuild_version = catpkg_catpkgsplit(match)
    if catpkg in exclude or pkg in exclude:
        log.debug('Ignoring %s.', catpkg)
        return None
    src_uris = await get_src_uris(match, repo_root)
    src_uri = next(iter(src_uris), '')
    if cat.startswith(('acct-', 'virtual')) or settings.type_packages.get(catpkg) == TYPE_NONE:
        log.debug('Ignoring %s.', catpkg)
        return None
    log.info('Processing: %s | Version: %s', catpkg, ebuild_version)
    last_version = hash_date = top_hash = url = ''
    ebuild = Path(repo_root) / catpkg / f'{pkg}-{ebuild_version}.ebuild'
    egit, branch = get_egit_repo(ebuild)
    if egit and (old_sha := get_old_sha(ebuild, '')):
        # Without a hash the trailing `/commit/` is read as part of the repository path, which
        # sends the lookup to a project that does not exist.
        egit = f'{egit}/commit/{old_sha}'
    if branch:
        settings.branches[catpkg] = branch
    if catpkg in settings.sync_version:
        matches_sync = await get_highest_matches([settings.sync_version[catpkg]], None, settings)
        if not matches_sync:
            log.error('No matches for %s.', catpkg)
            return None
        _, _, _, last_version = catpkg_catpkgsplit(matches_sync[0])
        last_version = _REVISION_SUFFIX.sub('', last_version)
    if settings.type_packages.get(catpkg) == TYPE_DAVINCI:
        last_version = await get_latest_davinci_package(pkg)
    elif settings.type_packages.get(catpkg) == TYPE_IDA_FREE:
        last_version = await get_latest_ida_free_package(match, settings)
    elif settings.type_packages.get(catpkg) == TYPE_METADATA:
        last_version, top_hash, hash_date, url = await parse_metadata(str(repo_root), match,
                                                                      settings)
    elif settings.type_packages.get(catpkg) == TYPE_DIRECTORY:
        url, _ = settings.custom_livechecks[catpkg]
        last_version, url = await get_latest_directory_package(url, match, settings)
    elif settings.type_packages.get(catpkg) == TYPE_CHANGELOG:
        changelog_url, _ = settings.custom_livechecks[catpkg]
        last_version = await get_latest_changelog_package(match, changelog_url, settings)
    elif settings.type_packages.get(catpkg) == TYPE_REPOLOGY:
        package, _ = settings.custom_livechecks[catpkg]
        last_version = await get_latest_repology(match, settings, package)
    elif settings.type_packages.get(catpkg) == TYPE_REGEX:
        url, regex = settings.custom_livechecks[catpkg]
        last_version, hash_date, url = await get_latest_regex_package(match, url, regex, settings)
    elif settings.type_packages.get(catpkg) == TYPE_CHECKSUM:
        headers = settings.request_headers.get(catpkg, {})
        params = settings.request_params.get(catpkg, {})
        check_url = settings.custom_livechecks.get(catpkg, (src_uri, ''))[0]
        last_version, hash_date, url = await get_latest_checksum_package(check_url,
                                                                         match,
                                                                         str(repo_root),
                                                                         headers=headers,
                                                                         params=params)
    elif settings.type_packages.get(catpkg) == TYPE_LOCATION_CHECKSUM:
        headers = settings.request_headers.get(catpkg, {})
        params = settings.request_params.get(catpkg, {})
        check_url = settings.custom_livechecks.get(catpkg, (src_uri, ''))[0]
        last_version, hash_date, url = await get_latest_location_checksum_package(check_url,
                                                                                  match,
                                                                                  str(repo_root),
                                                                                  headers=headers,
                                                                                  params=params)
    elif settings.type_packages.get(catpkg) == TYPE_COMMIT:
        last_version, top_hash, hash_date, url = await parse_url(egit,
                                                                 match,
                                                                 settings,
                                                                 force_sha=True)
    else:
        package_uris = _package_src_uris(src_uris, pkg, ebuild_version)
        if egit:
            log.debug('Trying EGIT_REPO_URI for %s: %s', catpkg, egit)
            last_version, top_hash, hash_date, url = await parse_url(egit,
                                                                     match,
                                                                     settings,
                                                                     force_sha=True)
        if not last_version and not top_hash:
            last_version, top_hash, hash_date, url = await _check_src_uris(
                match, catpkg, settings, package_uris)
        if not last_version and not top_hash:
            log.debug('Trying metadata.xml for %s.', catpkg)
            last_version, top_hash, hash_date, url = await parse_metadata(
                str(repo_root), match, settings)
        homepage = ' '.join(await get_aux(match, ['HOMEPAGE'], mytree=str(repo_root)))
        homes = [x for x in homepage.split(' ') if x]
        for home in homes:
            if not last_version and not top_hash:
                log.debug('Trying HOMEPAGE for %s: %s', catpkg, home)
                last_version, top_hash, hash_date, url = await parse_url(home,
                                                                         match,
                                                                         settings,
                                                                         force_sha=False)
        if not last_version and not top_hash:
            log.debug('Trying repology for %s.', catpkg)
            last_version = await get_latest_repology(match, settings)
        if not last_version and not top_hash:
            log.debug('Trying directory listing for %s.', catpkg)
            for listing in (*package_uris, *homes):
                last_version, url = await get_latest_directory_package(listing, match, settings)
                if last_version:
                    break

    if last_version or top_hash:
        log.debug('Inserting %s: %s -> %s : %s', catpkg, ebuild_version, last_version, top_hash)
        return (cat, pkg, ebuild_version, last_version, top_hash, hash_date, url)
    log.debug('Ignoring %s. Update not available.', catpkg)
    return None


STALL_REPORT_INTERVAL = 30.0
"""Seconds between reports of package checks that have not finished yet.

:meta hide-value:
"""
_STALL_REPORT_NAMES = 10


async def _watch_in_flight(in_flight: Mapping[str, float], interval: float) -> None:
    while True:
        await asyncio.sleep(interval)
        now = asyncio.get_running_loop().time()
        if not (stalled := sorted(
            ((now - started, name)
             for name, started in in_flight.items() if now - started >= interval),
                reverse=True)):
            continue
        log.warning(
            'Still waiting on %d package check%s (longest first): %s. Enable debug logging to see '
            'the last URL fetched for each.', len(stalled), 's' if len(stalled) != 1 else '',
            ', '.join(
                f'{name} ({elapsed:.0f}s)' for elapsed, name in stalled[:_STALL_REPORT_NAMES]))


def _newest_result(results: Iterable[tuple[str, str, str, str]]) -> tuple[str, str, str, str]:
    """
    Select the result with the highest version.

    A result with a commit hash and no version is used only when no result reports a version.
    Among results with equal versions, the first one wins.

    Parameters
    ----------
    results : Iterable[tuple[str, str, str, str]]
        Results as returned by :py:func:`parse_url`, in source priority order.

    Returns
    -------
    tuple[str, str, str, str]
        Last version, top hash, hash date, and URL of the selected result, or four empty strings.
    """
    newest: tuple[str, str, str, str] = ('', '', '', '')
    for result in results:
        version, top_hash, _, _ = result
        if not version and not top_hash:
            continue
        newest_version, newest_hash = newest[0], newest[1]
        nothing_yet = not newest_version and not newest_hash
        newer = bool(version) and (not newest_version or compare_versions(newest_version, version))
        if nothing_yet or newer:
            newest = result
    return newest


def _package_src_uris(src_uris: Sequence[str], pkg: str, ebuild_version: str) -> tuple[str, ...]:
    """
    Select the ``SRC_URI`` entries that point at the package itself.

    Vendor archives generated by livecheck, patches, patch archives, and signature or checksum
    files are skipped. The first remaining entry is always selected. Later entries are usually
    vendored dependencies or auxiliary files whose upstream versions are unrelated to the package.
    A later entry is selected only when its URL includes both the package name and the ebuild
    version (or its leading numeric part) as whole tokens. The name also matches with hyphens
    replaced by ``/`` or ``_`` and without a ``-bin`` suffix. When every entry is skipped, the
    first entry is selected.

    Parameters
    ----------
    src_uris : Sequence[str]
        Fetchable ``SRC_URI`` entries in ebuild order.
    pkg : str
        Package name without category.
    ebuild_version : str
        Version of the ebuild, with or without a revision suffix.

    Returns
    -------
    tuple[str, ...]
        Entries that refer to the package, in ``SRC_URI`` order.
    """
    candidates = [uri for uri in src_uris if not uri.lower().endswith(_SKIPPED_SRC_URI_SUFFIXES)]
    if not candidates:
        return tuple(src_uris[:1])
    version = _REVISION_SUFFIX.sub('', ebuild_version)
    numeric = _LEADING_NUMERIC.match(version)
    versions = dict.fromkeys((version, numeric.group(0) if numeric else version))
    version_pattern = re.compile('|'.join(
        rf'(?<![0-9.]){re.escape(candidate)}(?![0-9]|\.[0-9])' for candidate in versions))
    name = pkg.lower().removesuffix('-bin')
    names = dict.fromkeys((name, name.replace('-', '/'), name.replace('-', '_')))
    name_pattern = re.compile('|'.join(
        rf'(?<![a-z0-9]){re.escape(candidate)}(?![a-z0-9])' for candidate in names))
    return (candidates[0], *(uri for uri in candidates[1:]
                             if version_pattern.search(uri) and name_pattern.search(uri.lower())))


async def _check_src_uris(match: str, catpkg: str, settings: LivecheckSettings,
                          src_uris: Sequence[str]) -> tuple[str, str, str, str]:
    """
    Query every ``SRC_URI`` location of a package and return the newest result.

    Locations are queried concurrently. A location that is not updated upstream (for example a
    stale mirror) does not hide a newer version published at another location, and a location
    whose lookup fails is logged and skipped while another location succeeds. When every
    location fails, the first lookup error is raised. Cancellation always propagates.

    Parameters
    ----------
    match : str
        Ebuild atom string.
    catpkg : str
        Category and package name.
    settings : LivecheckSettings
        Livecheck settings.
    src_uris : Sequence[str]
        ``SRC_URI`` entries that refer to the package, in priority order.

    Returns
    -------
    tuple[str, str, str, str]
        Last version, top hash, hash date, and URL of the newest result.

    """
    for source in src_uris:
        log.debug('Trying SRC_URI for %s: %s', catpkg, source)
    outcomes = await asyncio.gather(
        *(parse_url(source, match, settings, force_sha=False) for source in src_uris),
        return_exceptions=True)
    results: list[tuple[str, str, str, str]] = []
    errors: list[Exception] = []
    for source, outcome in zip(src_uris, outcomes, strict=True):
        if isinstance(outcome, BaseException) and not isinstance(outcome, Exception):
            raise outcome
        if isinstance(outcome, Exception):
            errors.append(outcome)
            continue
        if outcome[0] or outcome[1]:
            log.debug('Found %s via SRC_URI %s: %s %s', catpkg, source, outcome[0], outcome[1])
        results.append(outcome)
    if errors and not results:
        raise errors[0]
    for source, outcome in zip(src_uris, outcomes, strict=True):
        if isinstance(outcome, Exception):
            log.warning('Skipping SRC_URI location %s of %s after a lookup error: %s', source,
                        catpkg, outcome)
    newest = _newest_result(results)
    if (found := sum(1 for result in results if result[0] or result[1])) > 1:
        log.debug('Selected newest result for %s from %d SRC_URI locations: %s %s', catpkg, found,
                  newest[0], newest[1])
    return newest


async def get_props(search_dir: Path,
                    repo_root: Path,
                    settings: LivecheckSettings,
                    names: Sequence[str] | None = None,
                    exclude: Sequence[str] | None = None,
                    parallel: int = 20,
                    *,
                    on_error: Callable[[str], None] | None = None) -> list[PropTuple]:
    """
    Get properties for packages in the search directory.

    Parameters
    ----------
    search_dir : Path
        Directory to search for ebuilds.
    repo_root : Path
        Repository root path.
    settings : LivecheckSettings
        Livecheck configuration.
    names : Sequence[str] | None
        Package names to check.
    exclude : Sequence[str] | None
        Package names to exclude.
    parallel : int
        Maximum number of packages to check concurrently.
    on_error : Callable[[str], None] | None
        Callback receiving each package atom whose detection failed. Failures are logged and
        remaining packages are checked.

    Returns
    -------
    list[PropTuple]
        Results from successful package checks.

    Raises
    ------
    click.Abort
    """
    exclude = exclude or []
    if not names:
        names = get_repository_catpkgs(search_dir, repo_root)
    matches_list = sorted(await get_highest_matches(names, repo_root, settings))
    log.info('Found %d ebuild%s.', len(matches_list), 's' if len(matches_list) != 1 else '')
    if not matches_list:
        log.error('No matches!')
        raise click.Abort
    sem = asyncio.Semaphore(parallel)
    total = len(matches_list)
    completed = 0
    in_flight: dict[str, float] = {}

    async def _bounded(match_: str) -> PropTuple | None:
        nonlocal completed
        async with sem:
            in_flight[match_] = asyncio.get_running_loop().time()
            request_failures = get_request_failure_count()
            try:
                result = await _check_one_package(match_, settings, repo_root, exclude)
                if result is None and get_request_failure_count() > request_failures:
                    log.error(
                        'Could not determine an upstream version for `%s` after HTTP failures.',
                        match_)
                    if on_error is not None:
                        on_error(match_)
            except Exception:
                log.exception('Update detection failed for `%s`; skipping.', match_)
                if on_error is not None:
                    on_error(match_)
                result = None
            finally:
                del in_flight[match_]
            completed += 1
            if settings.progress_flag:
                log.info('Progress: %d/%d packages checked.', completed, total)
            return result

    watchdog = asyncio.create_task(_watch_in_flight(in_flight, STALL_REPORT_INTERVAL))
    try:
        results = await asyncio.gather(*(_bounded(m) for m in matches_list))
    finally:
        watchdog.cancel()
    return [r for r in results if r is not None]


def _repo_key(url: str) -> str:
    """
    Normalise a forge URL down to the repository it points at.

    Parameters
    ----------
    url : str
        URL to inspect.

    Returns
    -------
    str
        ``host/owner/repo`` in lower case, or an empty string if ``url`` is not a forge URL.
    """
    parsed = urlparse(url.removeprefix('mirror+'))
    parts = [p for p in parsed.path.split('/') if p]
    if not parsed.netloc or len(parts) < 2:  # ruff:ignore[magic-value-comparison]
        return ''
    return f'{parsed.netloc}/{parts[0]}/{parts[1].removesuffix(".git")}'.lower()


def _sha_for_repo(content: str, url: str) -> str | None:
    """
    Find the commit an ebuild pins for one particular repository.

    Parameters
    ----------
    content : str
        Full text of the ebuild.
    url : str
        URL of the repository being checked.

    Returns
    -------
    str | None
        The commit pinned for that repository, an empty string when the repository is referenced
        but pinned by tag rather than by commit, or ``None`` when the ebuild does not reference it
        (leaving the caller to fall back to its other strategies).
    """
    if not (wanted := _repo_key(url)):
        return None
    variables = {
        m.group(1): m.group(2)
        for m in re.finditer(r'^(\w+)=["\']?([a-f0-9]{40})["\']?\s*$', content, re.MULTILINE)
    }
    found = False
    for match in re.finditer(r'(?:mirror\+)?https?://\S+', content):
        candidate = match.group(0).rstrip('"\'')
        if _repo_key(candidate) != wanted:
            continue
        # Only a source archive can pin by tag. A homepage or tree URL pins nothing, and the commit
        # may live in a variable used by a SRC_URI this function cannot match.
        if not _ARCHIVE_URL.search(candidate):
            continue
        found = True
        if sha := re.search(r'\b([a-f0-9]{40})\b', candidate):
            return sha.group(1)
        for var in re.findall(r'\$\{(\w+)(?::[^}]*)?\}', candidate):
            if var in variables:
                return variables[var]
    # Referenced only by tag, so there is no commit to compare.
    return '' if found else None


def get_old_sha(ebuild: Path, url: str) -> str:
    """
    Get the old SHA from an ebuild file, checking named variables, bare hex strings, and URL.

    Parameters
    ----------
    ebuild : Path
        Path to the ebuild file.
    url : str
        Source URI used to derive a fallback hash from the path segment.

    Returns
    -------
    str
        Commit hash if found, otherwise a hash extracted from the URL tail.
    """
    sha_pattern = re.compile(r'(SHA|COMMIT|EGIT_COMMIT)=["\']?([a-f0-9]{40})')
    bare_sha_pattern = re.compile(r'\b[a-f0-9]{40}\b')

    with Path(ebuild).open(encoding='utf-8') as file:
        lines = file.readlines()
    content = ''.join(lines)

    # git-r3 ebuilds pin the commit in EGIT_COMMIT rather than in the repository URL.
    if ((wanted := _repo_key(url)) and (egit_commit := _EGIT_COMMIT_ASSIGNMENT.search(content))
            and _repo_key(get_egit_repo(ebuild)[0]) == wanted):
        return egit_commit.group(1)

    # An ebuild may pin several repositories, and comparing another one's pin against this
    # repository's HEAD reports a difference on every run.
    if (repo_sha := _sha_for_repo(content, url)) is not None:
        return repo_sha

    for line in lines:
        if match := sha_pattern.search(line):
            return match.group(2)

    for line in lines:
        if match := bare_sha_pattern.search(line):
            return match.group(0)

    last_part = urlparse(url).path.rsplit('/', 1)[-1] if '/' in url else url
    return extract_sha(last_part)


def _template_identifiers(value: str) -> frozenset[str]:
    return frozenset(identifier for match in Template.pattern.finditer(value)
                     if (identifier := match.group('named') or match.group('braced')))


def _ver_cut(version: str, range_: str) -> str:
    first, dash, last = range_.partition('-')
    stop = int(last) if last else (None if dash else int(first))
    components: list[tuple[str, str]] = _VERSION_COMPONENT.findall(version)[int(first) - 1:stop]
    if not components:
        return ''
    return components[0][1] + ''.join(separator + component
                                      for separator, component in components[1:])


def _ebuild_variables(ebuild: Path) -> dict[str, str]:
    category, package, version, revision = catpkgsplit2(
        f'{ebuild.parent.parent.name}/{ebuild.stem}')
    return {
        'CATEGORY': category or '',
        'P': f'{package}-{version}',
        'PF': ebuild.stem,
        'PN': package,
        'PR': revision,
        'PV': version,
        'PVR': version if revision == 'r0' else f'{version}-{revision}'
    }


def _skip_unsupported_expansions(value: str, field: str, ebuild: Path) -> str:
    if any(
            match.group('invalid') is not None and value.startswith(('${', '$('), match.start())
            for match in Template.pattern.finditer(value)):
        log.warning('Skipping %s `%s` in `%s` due to an unsupported expansion.', field, value,
                    ebuild)
        return ''
    return value


def get_egit_repo(ebuild: Path) -> tuple[str, str]:
    egit = branch = ''
    with Path(ebuild).open(encoding='utf-8') as file:
        for line in file:
            if match := _EGIT_REPO_URI_ASSIGNMENT.search(line):
                egit = match.group(2)
            if match := _EGIT_BRANCH_ASSIGNMENT.search(line):
                branch = match.group(2)
    if _VER_CUT.search(branch):
        version = _ebuild_variables(ebuild)['PV']
        branch = _VER_CUT.sub(lambda match: _ver_cut(version, match.group(1)), branch)
    egit = _skip_unsupported_expansions(egit, 'EGIT_REPO_URI', ebuild)
    branch = _skip_unsupported_expansions(branch, 'EGIT_BRANCH', ebuild)
    egit_variables = _template_identifiers(egit)
    branch_variables = _template_identifiers(branch)
    if egit_variables or branch_variables:
        variables = _ebuild_variables(ebuild)
        if egit_variables.difference(variables):
            log.debug('Skipping unresolved EGIT_REPO_URI `%s`.', egit)
            egit = ''
        elif egit_variables:
            egit = Template(egit).safe_substitute(variables)
        if branch_variables.difference(variables):
            branch = ''
        elif branch_variables:
            branch = Template(branch).safe_substitute(variables)
    return egit, branch


def str_version(version: str, sha: str) -> str:
    return version + f' ({sha})' if sha else version


def _version_series_expression(branch: str, version: str) -> str:
    series = branch.removeprefix('v')
    count = series.count('.') + 1
    if not series or series != _ver_cut(_REVISION_SUFFIX.sub('', version), f'1-{count}'):
        return branch
    return f'{branch.removesuffix(series)}$(ver_cut {1 if count == 1 else f"1-{count}"})'


def _pkgdev_message_args(cp: str, old_version: str, new_version: str, *,
                         replace_old: bool) -> tuple[str, ...]:
    # pkgdev does not generate a summary for a revision bump. It opens an editor instead, and the
    # commit is aborted when no terminal is attached.
    if catpkgsplit2(f'{cp}-{new_version}')[3] == 'r0':
        return ()
    summary = f'add {new_version}, drop {old_version}' if replace_old else f'add {new_version}'
    return '-m', f'{cp}: {summary}'


def update_egit_branch(ebuild_content: str, branch: str, *, version: str = '') -> str:
    """
    Add or replace ``EGIT_BRANCH`` in ebuild content.

    Parameters
    ----------
    ebuild_content : str
        Full ebuild file text.
    branch : str
        Branch name to write.
    version : str
        Version of the ebuild being written. When ``branch`` is the release series of
        ``version`` (for example ``2.10`` or ``v2.10`` for ``2.10.4``) and the ebuild uses EAPI 7
        or later, a ``ver_cut`` expression is written instead of the literal branch name.

    Returns
    -------
    str
        Ebuild text with ``EGIT_BRANCH`` updated when a branch is available.
    """
    if not branch:
        return ebuild_content
    if (version and (eapi := _EAPI_ASSIGNMENT.search(ebuild_content))
            and int(eapi.group(1)) >= _VER_CUT_MIN_EAPI):
        branch = _version_series_expression(branch, version)
    branch_line = f'EGIT_BRANCH="{branch}"'
    content, replaced = re.subn(r'^EGIT_BRANCH=.*$',
                                branch_line,
                                ebuild_content,
                                count=1,
                                flags=re.MULTILINE)
    if replaced:
        return content
    for anchor in ('EGIT_COMMIT', 'EGIT_REPO_URI'):
        if match := re.search(rf'^{anchor}=.*$', ebuild_content, flags=re.MULTILINE):
            return ebuild_content[:match.end()] + '\n' + branch_line + ebuild_content[match.end():]
    return ebuild_content


DATE_LENGTH_8 = 8
DATE_LENGTH_6 = 6
FULL_SHA_LENGTH = 40
"""Length of a full SHA-1 hash."""
SHORT_SHA_LENGTH = 7
"""Length of a short SHA-1 hash."""


def replace_date_in_ebuild(ebuild: str, new_date: str, cp: str) -> str:
    short_date = new_date[2:]
    pattern = re.compile(r'(\d{4,8})')

    def replace_match(match: Match[str]) -> str:
        matched_text = match.group(0)
        if len(matched_text) == DATE_LENGTH_8 and matched_text.isdigit():
            return new_date
        if len(matched_text) == DATE_LENGTH_6 and matched_text.isdigit():
            return short_date
        return matched_text

    n = pattern.sub(replace_match, ebuild)

    _, _, old_version, _ = catpkgsplit2(f'{cp}-{ebuild}')
    _, _, new_version, _ = catpkgsplit2(f'{cp}-{n}')
    return str(new_version) if old_version != new_version else n


async def execute_hooks(hook_dir: Path | None, action: str, search_dir: Path, cp: str,
                        str_old_version: str, str_new_version: str, old_sha: str, new_sha: str,
                        hash_date: str) -> None:
    if not hook_dir:
        return
    hook_path = hook_dir / action
    if not hook_path.is_dir():
        return
    for hook in sorted(hook_path.iterdir()):
        if hook.is_file() and os.access(hook, os.X_OK):
            log.debug('Running hook `%s`.', hook)
            proc = await asyncio.create_subprocess_exec(str(hook), str(search_dir), cp,
                                                        str_old_version, str_new_version, old_sha,
                                                        new_sha, hash_date)
            returncode = await proc.wait()
            if returncode != 0:
                msg = f'Hook `{hook}` exited with status {returncode}.'
                raise HookError(msg)


async def _restore_ebuild_state(new_filename: str, ebuild: Path, cp: str, search_dir: Path,
                                settings: LivecheckSettings, manifest: bytes | None,
                                content: str) -> None:
    """
    Restore the original ebuild and Manifest after a failed digest.

    Parameters
    ----------
    new_filename : str
        Path to the new ebuild that should be reverted.
    ebuild : Path
        Path to the original ebuild to restore when keeping old versions.
    cp : str
        Category and package name (``category/package``).
    search_dir : Path
        Port tree root containing the package directory.
    settings : LivecheckSettings
        Resolved livecheck settings for the run.
    manifest : bytes | None
        Manifest content before the update, or ``None`` when the package directory had no
        Manifest. Used when git is not in use.
    content : str
        Ebuild content before the update.
    """
    if settings.keep_old.get(cp, not settings.keep_old_flag):
        if settings.git_flag:
            proc = await asyncio.create_subprocess_exec(_resolved_executable('git'), 'mv',
                                                        new_filename, str(ebuild))
            await proc.wait()
        else:
            await AnyioPath(new_filename).rename(ebuild)
        # The moved file has the rewritten content of the new version.
        await AnyioPath(ebuild).write_text(content, encoding='utf-8')
    else:
        await AnyioPath(new_filename).unlink(missing_ok=True)
    manifest_path = Path(search_dir) / cp / 'Manifest'
    if settings.git_flag:
        proc = await asyncio.create_subprocess_exec(_resolved_executable('git'), 'checkout',
                                                    str(manifest_path))
        await proc.wait()
    elif manifest is None:
        await AnyioPath(manifest_path).unlink(missing_ok=True)
    else:
        await AnyioPath(manifest_path).write_bytes(manifest)


async def _recover_ebuild(new_filename: str, ebuild: Path, cp: str, search_dir: Path,
                          settings: LivecheckSettings, manifest: bytes | None,
                          content: str) -> None:
    """Recover ebuild to its original state after a failed digest."""
    try:
        await _restore_ebuild_state(new_filename, ebuild, cp, search_dir, settings, manifest,
                                    content)
    except OSError:
        log.exception('Error recovering `%s`.', new_filename)


def _retains_archive(extension: str, fetchlist: Mapping[str, Collection[str]],
                     recorded: Collection[str]) -> bool:
    """
    Check whether the original ``Manifest`` records the archive named after the version.

    Parameters
    ----------
    extension : str
        Filename suffix of the archive (for example ``-vendor.tar.xz``).
    fetchlist : Mapping[str, Collection[str]]
        Map of upstream filenames to mirror lists for the new ebuild.
    recorded : Collection[str]
        File names of the ``DIST`` entries of the original ``Manifest``.

    Returns
    -------
    bool
        ``True`` if the original ``Manifest`` records the archive.
    """
    # Every suffix is checked, including those of packages without a dependency archive, and
    # compute_vendor_archive_name logs a warning for a first SRC_URI file without an archive
    # extension.
    if not any(name.endswith(extension) for name in recorded):
        return False
    archive = compute_vendor_archive_name(extension, fetchlist)
    if archive not in recorded:
        return False
    # A revision bump does not change the version. A new archive under the same file name would
    # replace the published archive with different content and another checksum.
    log.info('Retaining `%s` from the Manifest of the same version.', archive)
    return True


async def do_main(  # ruff:ignore[complex-structure, too-many-branches, too-many-locals, too-many-statements]
        *, cat: str, ebuild_version: str, pkg: str, search_dir: Path, settings: LivecheckSettings,
        last_version: str, top_hash: str, hash_date: str, url: str, hook_dir: Path | None) -> None:
    cp = f'{cat}/{pkg}'
    ebuild = Path(search_dir) / cp / f'{pkg}-{ebuild_version}.ebuild'
    old_sha = ''
    top_branch = ''
    update_sha_too_source = settings.sha_sources.get(cp, None)
    github_releases_sha_source = (update_sha_too_source is not None
                                  and is_github_release_url(update_sha_too_source))
    if update_sha_too_source:
        log.debug('Package also needs a SHA update.')
        sha_source_settings = settings
        if github_releases_sha_source:
            # Drop the configured per-package branch so the release tag resolves on its own
            # ref instead of being pinned to a branch that may not contain it.
            sha_source_settings = copy(settings)
            sha_source_settings.branches = dict(settings.branches)
            sha_source_settings.branches.pop(cp, None)
        _, top_hash, hash_date, _ = await parse_url(update_sha_too_source,
                                                    f'{cp}-{ebuild_version}',
                                                    sha_source_settings,
                                                    force_sha=True)
        if not top_hash:
            log.warning('Could not get new SHA for %s.', update_sha_too_source)
            return
    if top_hash:
        old_sha = get_old_sha(ebuild, url)
        if len(old_sha) == SHORT_SHA_LENGTH:
            top_hash = top_hash[:SHORT_SHA_LENGTH]
        log.debug('Get old_sha = %s', old_sha)
    if not last_version:
        last_version = ebuild_version
    if hash_date:
        last_version = replace_date_in_ebuild(last_version, hash_date, cp)
    if last_version == ebuild_version and old_sha != top_hash and old_sha and top_hash:
        _, _, new_version, new_revision = catpkgsplit2(f'{cp}-{last_version}')
        new_revision = 'r' + str(int(new_revision[1:]) + 1)
        log.debug('Incrementing revision to %s.', new_revision)
        last_version = f'{new_version}-{new_revision}'
    log.debug('top_hash = %s', last_version)

    last_version = remove_leading_zeros(last_version)
    ebuild_version = remove_leading_zeros(ebuild_version)

    log.debug('Comparing current ebuild version %s with live version %s.', ebuild_version,
              last_version)
    if compare_versions(ebuild_version, last_version):
        dn = Path(ebuild).parent
        new_filename = f'{dn}/{pkg}-{last_version}.ebuild'
        _, _, _, new_version = catpkg_catpkgsplit(f'{cp}-{last_version}')
        _, _, _, old_version = catpkg_catpkgsplit(f'{cp}-{ebuild_version}')
        log.debug('Migrating from %s to %s.', ebuild, new_filename)
        no_auto_update_str = ' (no_auto_update)' if cp in settings.no_auto_update else ''
        str_new_version = str_version(new_version, top_hash)
        str_old_version = str_version(old_version, old_sha)
        log.info('%s/%s: %s -> %s%s', cat, pkg, str_old_version, str_new_version,
                 no_auto_update_str)

        if settings.auto_update_flag and cp not in settings.no_auto_update:
            if ((  # ruff:ignore[too-many-boolean-expressions]
                    cp in settings.dotnet_projects and not check_dotnet_requirements())
                    or (cp in settings.composer_packages and not check_composer_requirements())
                    or (settings.crates_packages.get(cp) and settings.crates_mode.get(
                        cp, 'archive') != 'native' and not check_crates_requirements())
                    or (cp in settings.maven_packages and not check_maven_requirements())
                    or (cp in settings.yarn_base_packages and not check_yarn_requirements())
                    or (cp in settings.nodejs_packages
                        and not check_nodejs_requirements(settings.get_package_manager(cp)))
                    or (cp in settings.gomodule_packages and not check_gomodule_requirements())):
                log.warning('Update is not possible.')
                return
            ebuild_path = AnyioPath(ebuild)
            original_content = content = await ebuild_path.read_text(encoding='utf-8')
            manifest_path = AnyioPath(Path(search_dir) / cp / 'Manifest')
            original_manifest = (await manifest_path.read_bytes()
                                 if await manifest_path.exists() else None)
            if top_hash and old_sha:
                content = content.replace(old_sha, top_hash)
                if len(old_sha) == FULL_SHA_LENGTH and len(top_hash) >= SHORT_SHA_LENGTH:
                    content = content.replace(old_sha[:SHORT_SHA_LENGTH],
                                              top_hash[:SHORT_SHA_LENGTH])
            if (github_releases_sha_source and update_sha_too_source and top_hash
                    and old_sha != top_hash and last_version):
                top_branch = await get_github_branch_for_commit(update_sha_too_source, last_version,
                                                                top_hash)
                if top_branch:
                    log.debug('Resolved branch for %s %s: %s.', cp, last_version, top_branch)
            content = update_egit_branch(content, top_branch, version=last_version)
            ps_ref = top_hash
            if not is_sha(top_hash) and cp in TAG_NAME_FUNCTIONS:
                ps_ref = TAG_NAME_FUNCTIONS[cp](top_hash)
            content = await process_submodules(cp, ps_ref, content, url)
            if url and 'files.pythonhosted.org/packages/' in url:
                new_path_dir = urlparse(url).path.rsplit('/', 1)[0]
                if (m := re.search(
                        r'files\.pythonhosted\.org(/packages/'
                        r'[a-f0-9]{2}/[a-f0-9]{2}/[a-f0-9]+)/', content)):
                    content = content.replace(m.group(1), new_path_dir)
            dn = Path(ebuild).parent
            log.debug('%s -> %s', ebuild, new_filename)
            if replace_old := settings.keep_old.get(cp, not settings.keep_old_flag):
                returncode = 0
                try:
                    if settings.git_flag:
                        proc = await asyncio.create_subprocess_exec(_resolved_executable('git'),
                                                                    'mv', str(ebuild), new_filename)
                        returncode = await proc.wait()
                    else:
                        ebuild.rename(new_filename)
                except OSError as e:
                    log.exception('Error moving `%s` to `%s`.', ebuild, new_filename)
                    raise UpdateError(new_filename) from e
                if returncode != 0:
                    log.error('Error moving `%s` to `%s`.', ebuild, new_filename)
                    raise UpdateError(new_filename)

            try:
                await AnyioPath(new_filename).write_text(content, encoding='utf-8')
            except OSError as e:
                log.exception('Error writing `%s`.', new_filename)
                await _recover_ebuild(new_filename, ebuild, cp, search_dir, settings,
                                      original_manifest, original_content)
                raise UpdateError(new_filename) from e
            await execute_hooks(hook_dir, 'pre', search_dir, cp, ebuild_version, last_version,
                                old_sha, top_hash, hash_date)
            if not settings.crates_packages.get(cp):
                await asyncio.to_thread(digest_ebuild, new_filename)
            fetchlist = await get_fetch_map(f'{cp}-{last_version}')
            archive_mode = settings.get_archive_mode(cp)
            recorded_archives: frozenset[str] = frozenset()
            # An archive is named after the first SRC_URI file, which does not always include the
            # version. Only a revision bump retains the dependencies of the recorded version.
            if (archive_mode == 'version' and not settings.dist_force_upload_flag
                    and catpkgsplit2(f'{cp}-{ebuild_version}')[2]
                    == catpkgsplit2(f'{cp}-{last_version}')[2]):
                recorded_archives = manifest_distfiles(original_manifest)
            # A digest of an ebuild without the URL of an archive drops the entry of the archive
            # from Manifest, and the next digest records the checksum of any file in DISTDIR with
            # the name of the archive. With the URL, Portage retains the recorded checksum and
            # fetches the archive again when the copy in DISTDIR differs in size.
            retained = frozenset(
                extension for extension in ('-crates.tar.xz', '-mvn.tar.xz', '-node_modules.tar.xz',
                                            '-nuget.tar.xz', '-vendor.tar.xz')
                if _retains_archive(extension, fetchlist, recorded_archives))
            updated_content = content
            if cp in settings.gomodule_packages and '-vendor.tar.xz' not in retained:
                content = remove_gomodule_url(content)
            if cp in settings.nodejs_packages and '-node_modules.tar.xz' not in retained:
                content = remove_nodejs_url(content)
            if cp in settings.composer_packages and '-vendor.tar.xz' not in retained:
                content = remove_composer_url(content)
            if settings.crates_packages.get(cp):
                try:
                    if settings.crates_mode.get(cp, 'archive') == 'native':
                        content = remove_native_crates(content)
                    elif '-crates.tar.xz' not in retained:
                        content = remove_crates_url(content)
                except RuntimeError:
                    await _recover_ebuild(new_filename, ebuild, cp, search_dir, settings,
                                          original_manifest, original_content)
                    raise
            if cp in settings.maven_packages and '-mvn.tar.xz' not in retained:
                content = remove_maven_url(content)
            if settings.dotnet_packages.get(cp) and '-nuget.tar.xz' not in retained:
                content = remove_dotnet_url(content)
            if updated_content != content:
                await AnyioPath(new_filename).write_text(content, encoding='utf-8')
            if not await asyncio.to_thread(digest_ebuild, new_filename):
                log.error('Error digesting `%s`.', new_filename)
                await _recover_ebuild(new_filename, ebuild, cp, search_dir, settings,
                                      original_manifest, original_content)
                if settings.crates_packages.get(cp):
                    msg = 'Could not digest sources for Rust dependencies.'
                    raise RuntimeError(msg)
                raise UpdateError(new_filename)
            if cp in settings.yarn_base_packages:
                await update_yarn_ebuild(new_filename, settings.yarn_base_packages[cp], pkg,
                                         settings.yarn_packages.get(cp))
            if settings.type_packages.get(cp) == TYPE_CHECKSUM:
                await update_checksum_metadata(f'{cp}-{last_version}',
                                               url,
                                               str(search_dir),
                                               headers=settings.request_headers.get(cp, {}),
                                               params=settings.request_params.get(cp, {}))
            if cp in settings.go_sum_uri:
                await update_go_ebuild(new_filename, top_hash, settings.go_sum_uri[cp])
            dist_settings = settings.dist_settings_for(cp)
            # Suffix of each dependency archive to the digest in its name in lockfile mode.
            archive_digests: dict[str, str | None] = {}
            if settings.crates_packages.get(cp):
                try:
                    if settings.crates_mode.get(cp, 'archive') == 'native':
                        updated_content = await update_native_crates_ebuild(
                            new_filename, settings.crates_path.get(cp), updated_content)
                    elif '-crates.tar.xz' not in retained:
                        archive_digests['-crates.tar.xz'] = await update_crates_ebuild(
                            new_filename,
                            settings.crates_path.get(cp),
                            fetchlist,
                            archive_mode=archive_mode,
                            dist_settings=dist_settings,
                            previous_digest=get_archive_digest(updated_content, '-crates.tar.xz'))
                except Exception:
                    await _recover_ebuild(new_filename, ebuild, cp, search_dir, settings,
                                          original_manifest, original_content)
                    raise
            if cp in settings.dotnet_projects:
                try:
                    await update_dotnet_ebuild(new_filename, settings.dotnet_projects[cp])
                    if settings.dotnet_packages.get(cp) and '-nuget.tar.xz' not in retained:
                        archive_digests['-nuget.tar.xz'] = await update_dotnet_archive_ebuild(
                            new_filename,
                            settings.dotnet_projects[cp],
                            fetchlist,
                            archive_mode=archive_mode,
                            dist_settings=dist_settings,
                            previous_digest=get_archive_digest(updated_content, '-nuget.tar.xz'))
                except Exception as e:
                    log.exception('Error updating .NET ebuild `%s`.', new_filename)
                    await _recover_ebuild(new_filename, ebuild, cp, search_dir, settings,
                                          original_manifest, original_content)
                    raise UpdateError(new_filename) from e
            if cp in settings.jetbrains_packages:
                await update_jetbrains_ebuild(new_filename)
            if cp in settings.maven_packages and '-mvn.tar.xz' not in retained:
                archive_digests['-mvn.tar.xz'] = await update_maven_ebuild(
                    new_filename,
                    settings.maven_path[cp],
                    fetchlist,
                    archive_mode=archive_mode,
                    dist_settings=dist_settings,
                    previous_digest=get_archive_digest(updated_content, '-mvn.tar.xz'))
            if cp in settings.nodejs_packages and '-node_modules.tar.xz' not in retained:
                archive_digests['-node_modules.tar.xz'] = await update_nodejs_ebuild(
                    new_filename,
                    settings.nodejs_path[cp],
                    fetchlist,
                    settings.get_package_manager(cp),
                    archive_mode=archive_mode,
                    dist_settings=dist_settings,
                    omit_dev=settings.omit_dev_dependencies(cp),
                    previous_digest=get_archive_digest(updated_content, '-node_modules.tar.xz'),
                    workspaces=settings.nodejs_workspaces.get(cp, ()))
            if cp in settings.gomodule_packages and '-vendor.tar.xz' not in retained:
                archive_digests['-vendor.tar.xz'] = await update_gomodule_ebuild(
                    new_filename,
                    settings.gomodule_path[cp],
                    fetchlist,
                    archive_mode=archive_mode,
                    dist_settings=dist_settings,
                    ignore_errors=settings.gomodule_ignore_errors.get(cp, False),
                    previous_digest=get_archive_digest(updated_content, '-vendor.tar.xz'))
            if cp in settings.composer_packages and '-vendor.tar.xz' not in retained:
                archive_digests['-vendor.tar.xz'] = await update_composer_ebuild(
                    new_filename,
                    settings.composer_path[cp],
                    fetchlist,
                    archive_mode=archive_mode,
                    dist_settings=dist_settings,
                    previous_digest=get_archive_digest(updated_content, '-vendor.tar.xz'))
            if archive_mode == 'lockfile':
                for extension, digest in archive_digests.items():
                    # Unlike an archive named after the version, the archive of the previous
                    # version exists. Retaining its name would digest cleanly with outdated
                    # dependencies.
                    if not digest:
                        log.error('Error updating the `%s` archive of `%s`.', extension,
                                  new_filename)
                        await _recover_ebuild(new_filename, ebuild, cp, search_dir, settings,
                                              original_manifest, original_content)
                        raise UpdateError(new_filename)
                    updated_content = replace_archive_digest(updated_content, extension, digest)
            if (updated_content != content or
                (settings.crates_packages.get(cp) and settings.crates_mode.get(cp) == 'native')):
                await AnyioPath(new_filename).write_text(updated_content, encoding='utf-8')
                if not await asyncio.to_thread(digest_ebuild, new_filename):
                    log.error('Error digesting `%s`.', new_filename)
                    await _recover_ebuild(new_filename, ebuild, cp, search_dir, settings,
                                          original_manifest, original_content)
                    if settings.crates_packages.get(cp):
                        msg = 'Could not digest the ebuild with Rust dependencies.'
                        raise RuntimeError(msg)
                    raise UpdateError(new_filename)
            if settings.git_flag:
                proc = await asyncio.create_subprocess_exec(_resolved_executable('ebuild'),
                                                            new_filename, 'digest')
                returncode = await proc.wait()
                if returncode == 0:
                    proc = await asyncio.create_subprocess_exec(
                        _resolved_executable('git'), 'add', new_filename,
                        str(Path(search_dir) / cp / 'Manifest'))
                    await proc.wait()
                    message_args = _pkgdev_message_args(cp,
                                                        ebuild_version,
                                                        last_version,
                                                        replace_old=replace_old)
                    try:
                        proc = await asyncio.create_subprocess_exec(_resolved_executable('pkgdev'),
                                                                    'commit',
                                                                    *message_args,
                                                                    cwd=str(Path(search_dir) / cp))
                        returncode = await proc.wait()
                    except OSError:
                        log.exception('Error committing %s.', new_filename)
                    if returncode != 0:
                        log.error('Error committing `%s`.', new_filename)
            await execute_hooks(hook_dir, 'post', search_dir, cp, ebuild_version, last_version,
                                old_sha, top_hash, hash_date)


async def _async_main(*,
                      search_dir: Path,
                      repo_root: str,
                      settings: LivecheckSettings,
                      package_names: Sequence[str],
                      exclude: tuple[str, ...] | None,
                      hook_dir: Path | None,
                      max_concurrent_http: int = 3,
                      parallel: int = 1) -> None:
    init_sessions(asyncio.Semaphore(max_concurrent_http))
    # pkgdev commits the shared index, including changes staged by other updates.
    sem = asyncio.Semaphore(1 if settings.git_flag else parallel)
    detection_failures: list[str] = []

    async def _bounded_do_main(cat: str, pkg: str, ebuild_version: str, last_version: str,
                               top_hash: str, hash_date: str, url: str) -> bool:
        async with sem:
            try:
                await do_main(cat=cat,
                              ebuild_version=ebuild_version,
                              hash_date=hash_date,
                              hook_dir=hook_dir,
                              last_version=last_version,
                              pkg=pkg,
                              search_dir=Path(repo_root),
                              settings=settings,
                              top_hash=top_hash,
                              url=url)
            except HookError as exc:
                log.error(  # ruff:ignore[logging-error-instead-of-exception]
                    '%s Skipping `%s/%s`.', exc, cat, pkg)
            except UpdateError:
                return True
            except Exception:
                log.exception('Unexpected error processing `%s/%s`; skipping.', cat, pkg)
                return True
        return False

    try:
        props = await get_props(search_dir,
                                Path(repo_root),
                                settings,
                                package_names,
                                exclude,
                                on_error=detection_failures.append,
                                parallel=parallel)
        failures = await asyncio.gather(*starmap(_bounded_do_main, props))
    except Exception:
        log.exception('Exception during processing.')
        raise
    finally:
        await close_sessions()
    if detection_failures or any(failures):
        raise click.exceptions.Exit(1)


@click.command(context_settings={'help_option_names': ['-h', '--help']})
@click.option('-a', '--auto-update', is_flag=True, help='Rename and modify ebuilds.')
@click.option('-d', '--debug', is_flag=True, help='Enable debug logging.')
@click.option('-D', '--development', is_flag=True, help='Include development packages.')
@click.option('--dist-github-repository',
              default='',
              help='GitHub `owner/repo` to upload vendor dist archives to as release assets.')
@click.option('--dist-github-release',
              default='',
              help='GitHub release tag to upload vendor dist archives under.')
@click.option('--dist-force-upload',
              is_flag=True,
              help='Force rebuild and re-upload of vendor dist archives even when present.')
@click.option('-e', '--exclude', multiple=True, help='Exclude package(s) from updates.')
@click.option('-g', '--git', is_flag=True, help='Use git and pkgdev to make changes.')
@click.option('-H',
              '--hook-dir',
              default=None,
              help='Run a hook directory scripts with various parameters.',
              type=click.Path(file_okay=False, exists=True, resolve_path=True, path_type=Path))
@click.option('-k', '--keep-old', is_flag=True, help='Keep old ebuild versions.')
@click.option('-M',
              '--max-concurrent-http',
              type=int,
              default=3,
              show_default=True,
              help='Maximum concurrent HTTP requests.')
@click.option('-p',
              '--parallel',
              type=int,
              default=os.cpu_count() or 1,
              show_default=True,
              help='Maximum parallel ebuilds to process.')
@click.option('-P', '--progress', is_flag=True, help='Enable progress logging.')
@click.option('--package-manager',
              type=click.Choice(sorted(PACKAGE_MANAGERS)),
              default='npm',
              show_default=True,
              help='Package manager to use for Node.js packages.')
@click.option('-W',
              '--working-dir',
              default='.',
              help='Working directory. Should be a port tree root.',
              type=click.Path(file_okay=False,
                              exists=True,
                              resolve_path=True,
                              readable=True,
                              path_type=Path))
@click.argument('package_names', nargs=-1)
def main(working_dir: Path,
         dist_github_release: str = '',
         dist_github_repository: str = '',
         exclude: tuple[str, ...] | None = None,
         hook_dir: Path | None = None,
         max_concurrent_http: int = 3,
         package_names: tuple[str, ...] | list[str] | None = None,
         parallel: int = 1,
         *,
         auto_update: bool = False,
         debug: bool = False,
         development: bool = False,
         dist_force_upload: bool = False,
         git: bool = False,
         keep_old: bool = False,
         progress: bool = False,
         package_manager: str = 'npm') -> None:
    """Update ebuilds to their latest versions."""  # ruff:ignore[undocumented-raised-exception]
    # Colour only a terminal; a pipe or log file gets plain text.
    setup_logging(debug=debug,
                  log_colors={'INFO': 'green'},
                  no_color=not sys.stderr.isatty(),
                  loggers={
                      'livecheck': {},
                      'niquests': {},
                      'niquests_cache': {},
                      'quic': {
                          'level': 'ERROR'
                      },
                      'urllib3': {},
                      'urllib3._async.connectionpool': {
                          'level': 'DEBUG' if debug else 'ERROR'
                      },
                      'urllib3.connectionpool': {
                          'level': 'DEBUG' if debug else 'ERROR'
                      },
                      'urllib3.util.retry': {
                          'level': 'DEBUG' if debug else 'ERROR'
                      },
                      'urllib3_future': {},
                      'urllib3_future._async.connectionpool': {
                          'level': 'DEBUG' if debug else 'ERROR'
                      },
                      'urllib3_future.connectionpool': {
                          'level': 'DEBUG' if debug else 'ERROR'
                      },
                      'urllib3_future.util.retry': {
                          'level': 'DEBUG' if debug else 'ERROR'
                      }
                  })
    chdir(working_dir)
    if exclude:
        log.debug('Excluding %s.', ', '.join(exclude))
    search_dir = working_dir or Path()
    if auto_update and not os.access(search_dir, os.W_OK):
        msg = f'The directory "{working_dir}" must be writable because --auto-update is enabled.'
        raise click.ClickException(msg)
    repo_root, repo_name = get_repository_root_if_inside(search_dir)
    if not repo_root:
        log.error('Not inside a repository configured in repos.conf.')
        raise click.Abort
    if git:
        if not auto_update:
            log.error('Git option requires --auto-update.')
            raise click.Abort
        if not Path(repo_root, '.git').is_dir():
            log.error('Directory %s is not a git repository.', repo_root)
            raise click.Abort
        if not os.access(Path(repo_root, '.git'), os.W_OK):
            log.error('Directory %s/.git is not writable.', repo_root)
            raise click.Abort
        if not check_program('git', ['--version']):
            log.error('Git is not installed.')
            raise click.Abort
        if not check_program('pkgdev', ['--version']):
            log.error('pkgdev is not installed.')
            raise click.Abort
    log.debug('search_dir=%s repo_root=%s repo_name=%s', search_dir, repo_root, repo_name)
    settings = gather_settings(Path(repo_root))

    if (dist_github_repository and not dist_github_release) or (dist_github_release
                                                                and not dist_github_repository):
        msg = '`--dist-github-repository` and `--dist-github-release` must be used together.'
        raise click.ClickException(msg)
    settings.dist_github_release = dist_github_release
    settings.dist_github_repository = dist_github_repository
    settings.dist_force_upload_flag = dist_force_upload
    settings.auto_update_flag = auto_update
    settings.debug_flag = debug
    settings.development_flag = development
    settings.git_flag = git
    settings.keep_old_flag = keep_old
    settings.progress_flag = progress
    settings.default_package_manager = package_manager

    package_names_list = sorted(package_names or [])
    asyncio.run(
        _async_main(exclude=exclude,
                    hook_dir=hook_dir,
                    max_concurrent_http=max_concurrent_http,
                    package_names=package_names_list,
                    parallel=parallel,
                    repo_root=repo_root,
                    search_dir=search_dir,
                    settings=settings))
