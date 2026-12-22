<!-- markdownlint-configure-file {"MD024": { "siblings_only": true } } -->

# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.1/),
and this project adheres to
[Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [unreleased]

## [0.4.1] - 2026-12-22

### Fixed

- When livecheck could not write the new ebuild (for example, when another user was the owner of
  the ebuild), the update stopped with the ebuild renamed to the new version. With `--git` the
  rename remained in the index, and the `pkgdev commit` of the next update included it. When
  another user was the owner of `Manifest` as well, `pkgdev commit` failed for every later update
  in the pass. The previous ebuild is now restored, as after a failed digest.
- A revision bump in the `version` archive mode built each dependency archive again under the name
  of the published archive (`${P}-<suffix>`). The new archive could differ from the published one
  (`npm install` without a lockfile resolved newer dependencies), and `Manifest` then recorded a
  checksum that the published file did not match. On a revision bump, livecheck now retains an
  archive that `Manifest` records for the version, and `--dist-force-upload` builds the archive
  again.

## [0.4.0] - 2026-12-15

### Added

- Added the `gomodule_ignore_errors` package setting to run `go mod vendor -e`. `go mod vendor`
  resolves the `//go:embed` patterns of every package under every build tag, and it stopped on a
  pattern for files that the ebuild generates. `app-metrics/alloy` embeds `internal/web/ui/dist`,
  the web interface built in `src_compile`, and its vendor archive could not be built.

### Fixed

- Removing a dependency archive from `SRC_URI` also removed any other line that ended with its
  name, such as `unpack ${P}-vendor.tar.xz` inside `if has ${P}-vendor.tar.xz ${A}`. The ebuild
  then had an empty `if` block and could not be sourced (for example `dev-php/composer` 2.11.4).
  Only `SRC_URI` entries are removed now.
- When Portage could not source the new ebuild, the digest raised an exception that stopped the
  update, and the new ebuild remained in place. The digest now fails and the previous ebuild is
  restored.
- With `nodejs_omit_dev` and no lockfile, npm and pnpm still resolved development dependencies from
  the registry, and an unpublished development dependency failed the install (for example
  `@openchamber/account-core` 2.9.0 in `dev-util/openchamber` 2.10.0). livecheck now removes
  `devDependencies` from `package.json` before the install.
- A tag with a second counter after a pre-release, such as `1.0.0-rc.3.2`, was normalised to
  `1.0.0_rc32`. Portage sorts `1.0.0_rc32` after `1.0.0_rc4`. The second counter is now a patch
  level (`1.0.0_rc3_p2`).
- Any URL that identified the repository, including `HOMEPAGE`, counted as a tag pin. Snapshot
  ebuilds pinned with a variable such as `LIBRETRO_COMMIT_SHA`, or with a `SRC_URI` that writes the
  repository as `${MY_PN}`, received a new date but retained the old commit. Only archive URLs pin
  by tag now.
- Logs written to a file or a pipe included ANSI escape sequences unless `NO_COLOR` was set. Colour
  is now disabled when standard error is not a terminal. `NO_COLOR` and `FORCE_COLOR` still apply.
- An archive URL whose last path segment started with seven hexadecimal digits, such as
  `refs/tags/20260101.tar.gz`, was read as a short commit. Date-tagged packages were then tracked
  by the default branch and received the date of its newest commit as a new version.

## [0.3.0] - 2026-12-08

### Added

- Added `crates_mode` to select native Gentoo crate downloads or dependency archives. Native mode
  updates `CRATES` from `Cargo.lock` and uses `CARGO_CRATE_URIS`; archive mode remains the default.
- Added a list form of `nodejs_path` to run the package manager in further directories, relative to
  the first entry, such as an independent pnpm workspace with a separate lockfile. The
  `node_modules` directories of every install go into the same archive.
- Added `archive_mode` with the `lockfile` mode for the dependency archives of Composer, crates, Go
  modules, Maven, Node.js, and NuGet. Each archive is named after a digest of its dependencies, and
  a new version with the same digest reuses the archive of a previous version instead of building
  another. The Node.js digest covers the lockfiles and package manager settings, and the digest of
  the other archives covers the downloaded files.

### Changed

- The `node_modules` archive includes every `node_modules` directory that the install creates, such
  as the directory of each package in a pnpm workspace. Previously only the top-level directory was
  archived.
- pnpm installs run with `CI=true` and, when the project has a `pnpm-lock.yaml`, with
  `--frozen-lockfile`. Outside of CI, pnpm can link the dependencies from a store shared by the
  user.
- The `node_modules` archive is not written when it includes a symbolic link to a path outside of
  the archive.
- When the branch resolved for a GitHub release is the release series of the new version (for
  example `2.10` for `2.10.4`), `EGIT_BRANCH` is written as `$(ver_cut 1-2)` instead of the branch
  number. Ebuilds older than EAPI 7 receive the literal branch name. `EGIT_BRANCH` values with a
  `$(ver_cut ...)` expression are resolved when the ebuild is read.
- Archive crate mode accepts Git dependencies in `Cargo.lock` (for example the upstream forks that
  `sys-apps/pnpm` depends on). `cargo vendor` adds them to the archive. Previously the update
  aborted with `Unsupported crate source`. Native mode still rejects Git dependencies, because
  `CRATES` cannot express a Git source.

### Fixed

- With `--git` and more than one parallel update, `pkgdev commit` committed changes staged by
  other updates in the shared Git index. Updates now run one at a time with `--git`.
- A package with both `composer` and `gomodule` is reported as an error and is not updated. The
  archives of both end in `-vendor.tar.xz`, and the second overwrote the first.
- `EGIT_COMMIT` was not updated in git-r3 ebuilds that point at the repository under check without
  a commit in the URL, in `EGIT_REPO_URI` or `HOMEPAGE` (for example `dev-lang/php` and
  `dev-php/composer`). The new ebuild remained pinned to the previous commit, even when its version
  had the date of the new commit.
- With `--git`, a revision bump (for example `5.6.40_p20261024` to `5.6.40_p20261024-r1`) opened an
  editor for the commit message. pkgdev does not generate a summary for a revision bump, and
  without a terminal the commit was aborted with the change staged. Livecheck now passes the
  summary to `pkgdev commit` in the form `add <new>, drop <old>`, and a failed commit is logged as
  an error.
- When the commit of a GitHub release is not on a release series branch (for example after
  upstream merged and deleted the `2.10` branch), the default branch is written to `EGIT_BRANCH`
  if it includes the commit. Previously the stale branch remained and `git-r3` could not fetch it.
- Patches and patch archives listed in `SRC_URI` are no longer consulted as version sources. A
  patch downloaded from a release of another repository (for example `inquirerpy-0.3.4-*.patch.xz`
  from an overlay assets release) made its release tag appear as a newer package version.
- A canary build (for example `2.6.1-canary.20261102.3` on npm) was reported as the stable version
  `2.6.1`, and the update failed because the `2.6.1` file does not exist. The `canary` suffix is now
  read as a development version (`2.6.1_pre202611023`). It is offered only with `--development`
  or for a package with `development` set.
- After a failed automatic update, the previous ebuild was restored under its name with the
  content written for the new version (for example without the `node_modules` archive in
  `SRC_URI`). The previous content is now restored as well. A failed automatic update also makes
  livecheck exit with status 1.
- For a `SRC_URI` that downloads from a GitHub release, a tag without a published release (for
  example `v1.22.0` of `app-metrics/alloy-bin` while only `v1.22.0-rc.0` was published) was
  reported as the new version, and its download did not exist. A tag without a published release
  is now skipped.
- With a `*_path` option (for example `gomodule_path`), the first directory ending with the suffix
  was used even without the file the tool needs (`go.mod`, `package.json`, `Cargo.lock`, and
  others). In `app-metrics/alloy`, `/collector` also matched three
  `internal/component/database_observability/*/collector` directories without `go.mod`, and
  `go mod vendor` ran in the wrong one. Only a directory with the required file is now used.
- In native crate mode, a `SRC_URI` assignment indented inside a conditional (for example the
  release branch of an ebuild that also serves as the live template) was not detected. Each update
  added a second `SRC_URI+=" ${CARGO_CRATE_URIS}"` after `inherit`, although the ebuild already
  appended `${CARGO_CRATE_URIS}` in the release branch. Indented assignments are now detected, and
  a crate line added after an indented assignment uses the same indentation.

### Removed

- Support for Python 3.10. Python 3.11 or later is now required.

## [0.2.8] - 2026-09-23

### Added

- Added `crates` and `crates_path` settings to generate Gentoo crate archives from `Cargo.lock`
  with `cargo vendor --locked --versioned-dirs`. Cargo uses a temporary cache directory.
- Add the `nodejs_omit_dev` package setting. When enabled, the `node_modules` archive is built with
  the runtime dependencies only. The archive is only suitable for ebuilds that do not run a build
  step.
- Follow the branch head for GitLab ebuilds that pin a commit, as is already done for GitHub. A
  project with no tags previously did not report a version and fell through to the directory
  listing. On `gitlab.com`, GitLab responds to the directory listing request with a Cloudflare
  challenge. The commit is read from the path or from the `sha` query of an `/api/v4/projects/`
  URL, the branch comes from the `branch` setting, and the project's default branch is used when
  no branch is configured.
- Add the `handle_npm_prerelease` transformation function. npm writes the builds leading up to a
  release as `3.9.3-12`, which sanitising turned into `3.9.3.12`, a version _above_ the 3.9.3 it
  precedes. The function writes the counter with a `_pre` prefix instead.
- Query every `SRC_URI` location that refers to the package and select the highest version found.
  Generated vendor archives and signature or checksum files are skipped, the first remaining entry
  is always consulted, and a later entry is consulted when its URL includes both the package name
  and the ebuild version. Previously only the first `SRC_URI` entry was consulted, and a mirror
  that was not updated upstream hid newer releases published at other locations. Locations are
  queried concurrently, and a location whose lookup fails is skipped when the lookup at another
  location succeeds. `metadata.xml`, `HOMEPAGE`, Repology, and directory listings remain fallbacks
  used only when no `SRC_URI` location reports a version. `mirror+https://` entries are now
  recognised as source URIs.

### Changed

- Report connection errors and timeouts with concise messages. HTTP retry warnings and request
  tracebacks are shown only with `--debug`.
- Report hook failures without a traceback and include the hook path in debug messages.

### Fixed

- Restored Manifest content after an automatic update failed without `--git`. Digesting the new
  ebuild previously replaced distfile entries of the packaged version with entries for the new
  version.
- Restored original ebuild content and reported failures when crate downloads, archive generation,
  or digest steps failed. Unsupported crate dependency errors identified rejected sources.
- Declared `tomlkit` as a runtime dependency for crate archive generation.
- Continued checking remaining packages after an update detection exception and returned exit
  code 1 after processing successful results.
- Returned exit code 1 when HTTP failures prevented upstream version detection and no fallback
  produced a result, instead of reporting a successful run.
- Resolved PECL package names from download URLs, fixing HTTP 404 responses for `pecl-http`,
  whose upstream package name is `pecl_http`.
- Expanded package variables such as `${PN}` and `${PV}` in `EGIT_REPO_URI` and `EGIT_BRANCH`.
  Unresolved values are skipped instead of being sent to upstream services.
- Fixed missed upstream updates, including DaVinci Resolve, by revalidating cached HTTP responses
  on every request instead of reusing stale versions indefinitely.
- Ignore GitHub tags that sort above the packaged version but whose commit predates the packaged
  tag, such as a `v1.0.0` remaining on an abandoned branch next to the `v0.9.x` releases.
- Never propose a yanked PyPI release. `srsly` 3.0.0 was withdrawn but remains in the index, and it
  was offered over the current 2.5.3.
- Let a package's `pattern_version` or `transformation_function` decide the version instead of the
  tag identifying the packaged version. The reference still filters out tags of another scheme, but
  the reference no longer overwrites a rewrite that was configured for exactly the packaged tag.
- Stop appending an empty `/commit/` to `EGIT_REPO_URI` when the ebuild does not pin a hash. The
  trailing segment was read as part of the repository path. The lookup then requested a project
  that does not exist.
- Treat an ebuild that pins the commit of a GitHub release tag (for example the ROCm
  `therock-10.0` monorepo tags) as tracking that tag line. Newer tags on the same line are
  proposed instead of bumping the revision to the branch head on every run.
- Use the tag identifying the packaged version as the version reference when no other reference is
  known. Tags following another scheme (Go's `weekly.2012-03-27` next to `go1.27.1`) are no longer
  reported as updates. The GitHub tag list is now read page by page until the packaged version's
  tag is found.
- Preserve the explicit zero of PEP 440 pre-release counters. For example, `0.65b0` now becomes
  `0.65_beta0` instead of `0.65_beta`. PyPI serves the files under the form with the zero. An
  ebuild named after the shorter form fails to fetch.

## [0.2.7] - 2026-09-04

### Fixed

- Stop the fetcher used by `ebuild digest` from overwriting its own output. Portage hands the
  fetcher this process's terminal, so with several packages updated at once every `wget` progress
  bar redrew the same line and the log became unreadable. `FETCHCOMMAND` and `RESUMECOMMAND` now
  get `--no-verbose` (`wget`) or `--silent --show-error` (`curl`) before the configured arguments,
  which keeps one line per file and leaves errors visible
  ([#558](https://github.com/Tatsh/livecheck/issues/558)).

## [0.2.6] - 2026-08-05

### Fixed

- Match candidate tags against the fixed part of the `SRC_URI` tag name even when the ebuild
  version does not appear in it, which is the case whenever the ebuild renames the version through
  `MY_PV`. `games-emulation/dosbox-x` fetches `dosbox-x-v${MY_PV}.tar.gz`, so nothing rejected the
  unrelated `dosbox-x-wip-20180715-1600` tag, whose date read as version `20180715.1600` and beat
  every real release. A prefix consisting only of a `v` marker is still ignored, since a single
  repository often carries several tag schemes that all use it.
- Drop the digits of an unrecognised tag suffix instead of appending them to the version. The
  VapourSynth tag `R55-API4-test3` became `554` and was proposed as an update over version 74 of
  `media-video/vapoursynth`, and the ares tag `v105tr1` became `1051` the same way. Both now
  resolve to their release number, so the real newest tags (`R78` and `v148`) win.
- Strip a `.git` suffix only from the end of a repository name. It was previously stripped anywhere
  in the name, so `notofonts/notofonts.github.io` became `notofonts/notofontshub.io` and every tag
  and branch request for that repository returned a 404.
- Compare the commit belonging to the repository actually being checked. The old commit hash was
  read as the first 40-character hexadecimal string in the ebuild, which is the wrong one whenever
  an ebuild pins more than one repository: `sci-libs/coinhsl` compared the BuildTools pin against
  the commit of the ThirdParty-HSL tag and asked for a revision bump on every run.

## [0.2.5] - 2026-08-02

### Added

- Add support for extracting versions from changelog files.

### Changed

- GitHub tag lookups now use the paginated REST tags API (up to 100 tags) instead of the
  `tags.atom` feed, which only returns the 10 most recent tags. Stable releases are now detected
  even when they are buried under many newer prerelease tags (for example
  `dev-db/prisma-engines`). Note this adds one GitHub API request per tag-based package, so using
  an API token is recommended to avoid rate limiting.

### Fixed

- Ignore upstream tags that consist only of a pre-release qualifier and its counter, such as the
  `FFMS2beta10` tag on `media-video/ffms2`. Stripping the repository name left `beta10`, which was
  read as version `10` and proposed as an update over `5.0`.
- Apply a connect and read timeout (10 and 30 seconds) to every HTTP request. Requests made by the
  main fetch helper previously had no timeout at all, so a host that silently drops connections (for
  example the retired `cgit.freedesktop.org`) stalled the whole run indefinitely with no output.
  These requests also now go through the session's rate limiting and concurrency limiting, which
  they previously bypassed.
- Report package checks that have not finished after 30 seconds, naming each package and how long it
  has been running, so a stalled run identifies itself instead of appearing to hang.
- Discover packages with Portage's own `category/package` listing instead of globbing for
  `**/*.ebuild` and assuming the two parent directory names form an atom. An unrelated directory in
  the repository containing an ebuild (for example a scratch or build directory) previously aborted
  the whole run with `portage.exception.InvalidAtom`. A directory that looks like a category and
  contains ebuilds but is not listed in `profiles/categories` is now reported with a warning, and
  invalid package names (including ones passed on the command line) are skipped with a warning
  instead of raising.
- Keep the resolved commit hash from branch lookups in the GitHub and SourceHut handlers.
  Commit-pinned ebuilds (a commit SHA in `SRC_URI`) previously discarded the resolved commit and
  fell back to tag heuristics, which could propose wrong versions such as downgrading
  `app-emulation/basiliskii` to a stale tag.
- Continue processing the remaining packages when one package fails (for example a hook script
  error), instead of aborting the whole run. Unexpected errors are still reported with a non-zero
  exit code once every package has been attempted.
- Ignore date-only changelog headings (for example `## 2024-01-31`) when extracting versions, so
  they are no longer mistaken for releases on normal semantic-versioning packages.
- Verify that a candidate resolved by `get_github_branch_for_commit` is a real branch (via the
  GitHub branches API) before writing it to `EGIT_BRANCH`. The compare API also resolves tags, so a
  version that exists only as a tag (for example `dev-php/composer` `2.10.1`) was previously written
  as a branch, causing `git-r3` to fail because the tag ref has no matching `refs/heads/` entry. The
  existing branch (such as `main`) is now preserved when no version-derived branch exists.

## [0.2.4] - 2026-05-31

### Added

- Heuristic detection for NuGet packages, recognising
  `https://api.nuget.org/v3-flatcontainer/...`, `https://www.nuget.org/packages/...`, and
  `https://www.nuget.org/api/v2/package/...` URLs via both `parse_url` and `parse_metadata`
  (`<remote-id type="nuget">`). #429
- New `livecheck.json` configuration keys:
  - `dotnet_packages` (boolean) - opt-in to build a NuGet `packages/` vendor archive named
    `<pkg>-<ver>-nuget.tar.xz`.
  - `dist_github_repository` (string) - per-package override of `--dist-github-repository`.
  - `dist_github_release` (string) - per-package override of `--dist-github-release`.
- New CLI flags for uploading regenerated vendor archives (composer, gomodule, maven, nodejs,
  dotnet) as GitHub release assets:
  - `--dist-github-repository owner/repo`
  - `--dist-github-release tag`
  - `--dist-force-upload`

  When both the repository and release are configured (via CLI or per-package), every regenerated
  vendor archive is uploaded as a release asset. If the release does not exist, livecheck creates
  a draft release and logs a warning. If a same-named asset already exists, livecheck skips the
  rebuild unless `--dist-force-upload` is passed, in which case the existing asset is deleted and
  replaced.

- README section 'Uploading vendor dist archives to GitHub releases' documenting the new flags
  and config keys, with a callout advising users to keep GitHub immutable releases disabled.

### Changed

- Expanded `games-emulation/vita3k` submodule tracking to cover its full set of vendored
  dependencies (including `concurrentqueue`, `dirent`, `glslang`, `googletest`, `libadrenotools`,
  `psvpfstools`, and `substitute`) and namespaced the related SHA variable names by parent
  submodule (for example `LIBB64_SHA` → `PSVPFSTOOLS_LIBB64_SHA`) so nested submodules can be
  distinguished.

### Fixed

- Rolled back the renamed ebuild via the existing recovery path when `update_dotnet_ebuild` or
  the archive build raises (for example on a malformed `NUGETS=` block), instead of leaving the
  ebuild in a broken state.
- Resolved the GitHub branch that contains a commit when rewriting an ebuild to a new commit SHA,
  so `EGIT_BRANCH` points at a branch the commit actually belongs to. The lookup is now deferred
  until an ebuild rewrite is about to happen and skipped when the SHA is unchanged, avoiding
  unnecessary GitHub compare-API calls. #476

## [0.2.3] - 2026-05-08

### Fixed

- Honour `restrict_version` while checking a fixed major or minor version, so candidates outside
  that restricted prefix are filtered during package processing. #464
- Restored green `INFO` output and corrected progress logging flag behaviour after the upgrade to
  the latest `bascom` logging stack. #465

## [0.2.2] - 2026-05-02

### Fixed

- Reject candidate tags whose surrounding filename pattern does not match the current ebuild's
  reference, preventing false version updates when an upstream publishes an unrelated package
  (such as `helm-loki-7.0.0` being picked up for `loki-3.7.1`) under the same release feed. #461
- PyPI and directory-listing handlers strip the archive extension from the version reference
  before comparing against candidate filenames, so a release that ships only under a different
  archive format (e.g. switching from `.tar.gz` to `.zip`) is no longer silently skipped. The
  prefix check that filters unrelated upstream packages still applies.

## [0.2.1] - 2026-04-23

### Fixed

- Removed `pad_version_components` which was corrupting version comparisons by padding single-digit
  components with trailing zeros (e.g. `0.9.1` became `0.90.1`), causing downgrades to be reported
  as upgrades.

## [0.2.0] - 2026-04-22

### Added

- Custom handler for `dev-util/ida-free` to check IDA release notes. #423
- Handler for libretro packages to convert slash-based version tags to dots. #423
- Tests for edge cases in golang, ida_free, yarn, and main modules improving coverage to 99%.

### Changed

- Filter tags with long unrecognised suffixes (>10 characters) when they have trailing digits. #423
- Filter `^vcpkg-.*` tags to prevent incorrect version detection for rpcs3. #423
- Improved version padding to handle shorter versions correctly. #427
- Enhanced submodule processing to support nested submodules (3-tuple format). #427
- Better handling of SHA vs COMMIT variable names in ebuilds. #427
- Migrated the HTTP stack from `requests` to `niquests` with async sessions, SQLite-backed caching,
  and a shared concurrency semaphore. The GitHub session honours `retry-after`,
  `x-ratelimit-remaining`/`x-ratelimit-reset`, and 403 rate-limit bodies.
- Ebuild file I/O and portage metadata calls (`aux_get`, `xmatch`, `getFetchMap`) now run through
  async helpers so heuristic checks no longer block the event loop.
- Dropped 403 from the retry status list and capped retries at 3.
- Added debug logging for handler dispatch and progress.
- Added niquests and urllib3_future loggers to `setup_logging`.
- Converted `check_instance` dispatch to a `match` statement.
- Removed the 2+ ebuild filter from `get_highest_matches`.

### Fixed

- Fixed `update_go_ebuild()` to filter out `/go.mod` entries from `EGO_SUM`. #423
- Fixed `update_yarn_ebuild()` to write packages only once (was duplicating for each old line). #423
- Fixed PyPI URL path handling for pythonhosted.org links. #427
- Fixed ebuild manifest recovery when digest operations fail. #427
- Fixed vapoursynth version parsing to ignore test tags like `R71-limited-api-test1`. #423
- Fixed rpcs3 version parsing to ignore vcpkg dependency tags like `vcpkg-v1.0`. #423
- Fixed docstring section ordering in `livecheck/utils/portage.py` to resolve pydocstyle D420
  errors where 'See Also' appeared before 'Parameters' and 'Returns' sections.
- Closed the temporary file descriptor in `EbuildTempFile` explicitly rather than relying on
  garbage collection to release it.
- Fixed a crash when using `-a` (auto-update) caused by `portage.doebuild` calling
  `run_until_complete()` inside an already-running async event loop. Synchronous `digest_ebuild()`
  calls are now wrapped with `asyncio.to_thread()`.

### Removed

- Dropped Flatpak and Snap build pipelines.

## [0.1.4]

### Added

- Support for headers, query parameters, method, data, and `multiline` (for `regex.MULTILINE`) in
  `livecheck.json`. #249

## [0.1.3]

### Added

- Add configurable Node.js package manager support. #397 Thanks to @inode64.

### Fixed

- Detect compressed files with extension .gh.tar.gz

## [0.1.2]

### Added

- Maven support. #395 Thanks to @inode64.

### Changed

- Ignore releaseNum when normalizing DaVinci versions and return major.minor.
- Do not consider build numbers when normalising versions for Portage. #396 Thanks to @inode64.

### Fixed

- Fix the real SHA from GitHub for a version.

## [0.1.1]

## Changed

- Do not export `main` at the top level.

## [0.1.0]

### Added

- Added back Python 3.10 support.
- Support for URIs from BitBucket, Composer, CPAN, Davinci, PECL, Repology, Rubygems, SourceForge, and
  SourceHut. Thanks to @inode64.

### Changed

- Updated man page to not have unnecessary API docs.

### Fixed

- Always search for settings from the repository root even if inside a directory within.

## [0.0.9]

### Added

- Add Python 3.12 to CI
- Add `semver` setting (boolean) to control if automatic detection of semantic versioning is enabled
- Update `EGO_SUM` when updating a `go-module.eclass`-based ebuild
- Update `NUGETS` when updating a `dotnet.eclass`-based ebuild
- Update `YARN_PKGS` array when updating a `yarn.eclass`-based ebuild

### Changed

- Apply transformations to all versions found in the page before doing comparisons
- `special_vercmp`: invalid versions now return `1` (move back)
- Code organisation
- Switch to Ruff from Pylint

### Removed

- Remove Python 3.10 from CI

## [0.0.8]

### Added

- Added handler for `-pl[0-9]` as last number in version, for
  [qpxtool](https://github.com/speed47/qpxtool) releases

## [0.0.7]

### Added

- Added support for packages using `yarn.eclass`. The package URI must be the first `SRC_URI``
(first in`YARN_PKGS`).
- Added gitlab.gentoo.org to `GITLAB_HOSTNAMES`
- Added help text to CLI options.

### Changed

- Bumped dependencies

## [0.0.4] - 2023-09-05

### Fixed

- Added fix for packages that need to use transformation function `dotize`.

## [0.0.3] - 2023-09-05

### Fixed

- Fixed `--exclude` option.

## [0.0.1] - 2023-09-05

### Fixed

- When multiple ebuilds are in the same directory, only the latest one will be considered for updating.

[unreleased]: https://github.com/Tatsh/livecheck/compare/v0.4.1...HEAD
[0.4.1]: https://github.com/Tatsh/livecheck/compare/v0.4.0...v0.4.1
[0.4.0]: https://github.com/Tatsh/livecheck/compare/v0.3.0...v0.4.0
[0.3.0]: https://github.com/Tatsh/livecheck/compare/v0.2.8...v0.3.0
[0.2.8]: https://github.com/Tatsh/livecheck/compare/v0.2.7...v0.2.8
[0.2.7]: https://github.com/Tatsh/livecheck/compare/v0.2.6...v0.2.7
[0.2.6]: https://github.com/Tatsh/livecheck/compare/v0.2.5...v0.2.6
[0.2.5]: https://github.com/Tatsh/livecheck/compare/v0.2.4...v0.2.5
[0.2.4]: https://github.com/Tatsh/livecheck/compare/v0.2.3...v0.2.4
[0.2.3]: https://github.com/Tatsh/livecheck/compare/v0.2.2...v0.2.3
[0.2.2]: https://github.com/Tatsh/livecheck/compare/v0.2.1...v0.2.2
[0.2.1]: https://github.com/Tatsh/livecheck/compare/v0.2.0...v0.2.1
[0.2.0]: https://github.com/Tatsh/livecheck/compare/v0.1.4...v0.2.0
[0.1.4]: https://github.com/Tatsh/livecheck/compare/v0.1.3...v0.1.4
[0.1.3]: https://github.com/Tatsh/livecheck/compare/v0.1.2...v0.1.3
[0.1.2]: https://github.com/Tatsh/livecheck/compare/v0.1.1...v0.1.2
[0.1.1]: https://github.com/Tatsh/livecheck/compare/v0.1.0...v0.1.1
[0.1.0]: https://github.com/Tatsh/livecheck/compare/v0.0.13...v0.1.0
[0.0.9]: https://github.com/Tatsh/livecheck/compare/v0.0.8...v0.0.9
[0.0.8]: https://github.com/Tatsh/livecheck/compare/v0.0.7...v0.0.8
[0.0.7]: https://github.com/Tatsh/livecheck/compare/v0.0.6...v0.0.7
[0.0.4]: https://github.com/Tatsh/livecheck/compare/v0.0.3...v0.0.4
[0.0.3]: https://github.com/Tatsh/livecheck/compare/v0.0.2...v0.0.3
[0.0.1]: https://github.com/Tatsh/livecheck/releases/tag/v0.0.1
