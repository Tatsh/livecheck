# livecheck

<!-- WISWA-GENERATED-README:START -->

[![Python versions](https://img.shields.io/pypi/pyversions/livecheck.svg?color=blue&logo=python&logoColor=white)](https://www.python.org/)
[![PyPI - Version](https://img.shields.io/pypi/v/livecheck)](https://pypi.org/project/livecheck/)
[![GitHub tag (with filter)](https://img.shields.io/github/v/tag/Tatsh/livecheck)](https://github.com/Tatsh/livecheck/tags)
[![License](https://img.shields.io/github/license/Tatsh/livecheck)](https://github.com/Tatsh/livecheck/blob/master/LICENSE.txt)
[![GitHub commits since latest release (by SemVer including pre-releases)](https://img.shields.io/github/commits-since/Tatsh/livecheck/v0.4.0/master)](https://github.com/Tatsh/livecheck/compare/v0.4.0...master)
[![CodeQL](https://github.com/Tatsh/livecheck/actions/workflows/codeql.yml/badge.svg)](https://github.com/Tatsh/livecheck/actions/workflows/codeql.yml)
[![QA](https://github.com/Tatsh/livecheck/actions/workflows/qa.yml/badge.svg)](https://github.com/Tatsh/livecheck/actions/workflows/qa.yml)
[![Tests](https://github.com/Tatsh/livecheck/actions/workflows/tests.yml/badge.svg)](https://github.com/Tatsh/livecheck/actions/workflows/tests.yml)
[![Coverage Status](https://coveralls.io/repos/github/Tatsh/livecheck/badge.svg?branch=master)](https://coveralls.io/github/Tatsh/livecheck?branch=master)
[![Dependabot](https://img.shields.io/badge/Dependabot-enabled-blue?logo=dependabot)](https://github.com/dependabot)
[![Documentation Status](https://readthedocs.org/projects/livecheck/badge/?version=latest)](https://livecheck.readthedocs.org/?badge=latest)
[![mypy](https://www.mypy-lang.org/static/mypy_badge.svg)](https://mypy-lang.org/)
[![uv](https://img.shields.io/badge/uv-261230?logo=astral)](https://docs.astral.sh/uv/)
[![pytest](https://img.shields.io/badge/pytest-zz?logo=Pytest&labelColor=black&color=black)](https://docs.pytest.org/en/stable/)
[![Ruff](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/astral-sh/ruff/main/assets/badge/v2.json)](https://github.com/astral-sh/ruff)
[![Downloads](https://static.pepy.tech/badge/livecheck/month)](https://pepy.tech/project/livecheck)
[![Stargazers](https://img.shields.io/github/stars/Tatsh/livecheck?logo=github&style=flat)](https://github.com/Tatsh/livecheck/stargazers)
[![pre-commit.ci status](https://results.pre-commit.ci/badge/github/Tatsh/livecheck/master.svg)](https://results.pre-commit.ci/latest/github/Tatsh/livecheck/master)
[![Prettier](https://img.shields.io/badge/Prettier-black?logo=prettier)](https://prettier.io/)

[![@Tatsh](https://img.shields.io/badge/dynamic/json?url=https%3A%2F%2Fpublic.api.bsky.app%2Fxrpc%2Fapp.bsky.actor.getProfile%2F%3Factor=did%3Aplc%3Auq42idtvuccnmtl57nsucz72&query=%24.followersCount&label=Follow+%40Tatsh&logo=bluesky&style=social)](https://bsky.app/profile/Tatsh.bsky.social)
[![Buy Me A Coffee](https://img.shields.io/badge/Buy%20Me%20a%20Coffee-Tatsh-black?logo=buymeacoffee)](https://buymeacoffee.com/Tatsh)
[![Libera.Chat](https://img.shields.io/badge/Libera.Chat-Tatsh-black?logo=liberadotchat)](irc://irc.libera.chat/Tatsh)
[![Mastodon Follow](https://img.shields.io/mastodon/follow/109370961877277568?domain=hostux.social&style=social)](https://hostux.social/@Tatsh)
[![Patreon](https://img.shields.io/badge/Patreon-Tatsh2-F96854?logo=patreon)](https://www.patreon.com/Tatsh2)

<!-- WISWA-GENERATED-README:STOP -->

Tool for overlays to update ebuilds. Inspired by the MacPorts `port` subcommand of the same name
and [nvchecker](https://github.com/lilydjwg/nvchecker).

## Internal workings

The script searches for new versions at every `SRC_URI` location of the ebuild that refers to the
package, using logic for GitHub, PyPI, PECL, and other hosts, or the configuration in the
`livecheck.json` file within the same package directory. Vendor archives, patches, patch archives,
and signature or checksum files are skipped. The first remaining entry is always consulted, and a
later entry is consulted when its URL includes both the package name and the ebuild version. The
highest version found across the locations is selected, and a location that is not updated
upstream does not hide a newer version published at another one. When no location reports a
version, `metadata.xml`, `HOMEPAGE`, Repology, and directory listings are tried in turn. The ebuild
is automatically updated if `--auto-update` is passed.

It is recommended to use OAuth tokens for both Github and GitLab to avoid rate limiting problems
with the REST API. Use your secret storage to store `github.com`, `bitbucket.org` or `gitlab.com`
tokens with the `livecheck` user. See [keyring](https://github.com/jaraco/keyring) to manage tokens.

### Example: storing credentials

```shell
secret-tool store --label="Password for 'livecheck' on 'bitbucket.org'" service bitbucket.org username livecheck
```

## Installation

On Gentoo, add my overlay and install:

```shell
eselect overlay enable tatsh-overlay
emerge --sync
emerge livecheck
```

## Command line usage

```plain
Usage: livecheck [OPTIONS] [PACKAGE_NAMES]...

Options:
  -a, --auto-update            Rename and modify ebuilds.
  -d, --debug                  Enable debug logging.
  -D, --development            Include development packages.
  --dist-github-release TEXT   GitHub release tag to upload vendor dist
                               archives under.
  --dist-github-repository TEXT
                               GitHub `owner/repo` to upload vendor dist
                               archives to as release assets.
  --dist-force-upload          Force rebuild and re-upload of vendor dist
                               archives even when present.
  -e, --exclude TEXT           Exclude package(s) from updates.
  -g, --git                    Use git and pkgdev to make changes.
  -H, --hook-dir               Run a hook directory scripts with various parameters.
  -k, --keep-old               Keep old ebuild versions.
  -p, --progress               Enable progress logging.
  --package-manager [npm|pnpm|yarn]
                               Package manager to use for Node.js packages.
  -W, --working-dir DIRECTORY  Working directory. Should be a port tree root.
  --help                       Show this message and exit.
```

### Uploading vendor dist archives to GitHub releases

When `--auto-update` regenerates a vendor archive (Composer, Go modules, Maven, Node modules, or
NuGet packages), the file is normally written only into `DISTDIR`. Pass both
`--dist-github-repository owner/repo` and `--dist-github-release tag` to additionally publish the
archive as an asset of that release. Per-package overrides may also be set in `livecheck.json` with
the keys `dist_github_repository` and `dist_github_release`.

By default the asset is **skipped entirely** (no rebuild, no upload) if a release asset with the
expected filename is already present; pass `--dist-force-upload` to rebuild and replace it. When
the release does not exist, livecheck creates it as a **draft** and logs a warning instructing you
to publish it from the GitHub UI so Portage can fetch the assets.

> [!IMPORTANT]
> Do **not** enable [immutable releases](https://docs.github.com/en/repositories/releasing-projects-on-github/about-releases#about-release-immutability)
> on the destination repository. Replacing an existing asset requires deleting the previous one,
> which is forbidden once a release is marked immutable, and the upload step will fail.

## Heuristic update detection

This package can do automated lookups based on commonly used hosts. Currently:

- Bitbucket
- Davinci products
- Github archives
- Github commit hashes
- Github releases
- GitLab releases
- Hex-Rays for IDA Free
- JetBrains products
- NuGet
- PECL
- Packages from Yarn and NPM
- Perl CPAN
- PyPI
- Raphnet
- Repology
- RubyGems
- SourceHut releases / commit hashes
- SourceForge

This works as long as the version system is usable with Portage's version
comparison function. For anything else, see [Package configuration](#package-configuration).

## Package configuration

For packages that will not work with heuristic checking, a configuration file named `livecheck.json`
can be placed in the directory alongside the ebuild.

### Configuration keys

- `archive_mode` - string - Source of the name of each dependency archive (Composer, crates in
  `archive` mode, Go modules, Maven, Node.js, and NuGet), `version` (default) or `lockfile`. With
  `version`, an archive is `${P}-<suffix>`. A revision bump does not change `${P}`, and livecheck
  retains the archive and the checksum that `Manifest` records for the version unless
  `--dist-force-upload` is passed. With `lockfile`, an archive is `${PN}-<digest>-<suffix>`, such as
  `${PN}-<digest>-vendor.tar.xz`. Versions with the same digest share the archive, and livecheck
  never rebuilds or replaces an archive named after a digest, even with `--dist-force-upload`. For
  Node.js the digest covers the lockfiles and package manager settings, and livecheck skips the
  install when the archive exists. For the other archives livecheck downloads the dependencies of
  each version, and the digest covers the downloaded files, apart from the download records of Maven
  Resolver. Member paths are relative to the directory with the project file (`composer.json`,
  `go.mod`, `package.json`, `pom.xml`, or the .NET project), and the ebuild unpacks the archive in
  that directory. The crate archive retains `cargo_home/gentoo/` relative to `WORKDIR`.
- `branch` - string- The GitHub branch name to use for commits.
- `composer_packages` - boolean - Download composer vendor modules. With `gomodule_packages` as
  well, livecheck reports an error and does not update the package.
- `composer_path` - path - Where is 'composer.json' located (need composer_packages).
- `crates` - boolean - Update Rust dependencies using versions from `Cargo.lock`.
- `crates_mode` - string - Rust dependency packaging, `archive` (default) or `native`
  (requires `crates`).
- `crates_path` - path - Source subdirectory with `Cargo.toml` and `Cargo.lock` (requires `crates`).
- `dist_github_release` - string - Per-package override for `--dist-github-release`.
- `dist_github_repository` - string - Per-package override for `--dist-github-repository`
  (`owner/repo`).
- `dotnet_packages` - boolean - Build a NuGet packages vendor archive
  (`-nuget.tar.xz`).
- `dotnet_project` - path - Project or solution file (`.csproj` / `.sln`) used by
  `dotnet restore`.
- `maven_packages` - boolean - Download Maven dependencies.
- `maven_path` - path - Where is 'pom.xml' located (need maven_packages).
- `development` - bool - Include development packages.
- `gomodule_ignore_errors` - boolean - Run `go mod vendor -e` and build the vendor archive despite
  errors loading packages (need gomodule_packages). `go mod vendor` resolves the `//go:embed`
  patterns of every package under every build tag and stops on a pattern for files that the ebuild
  generates, such as a web interface built in `src_compile`. With this setting, an error that omits
  a package from the archive is only detected when the ebuild is built.
- `gomodule_packages` - boolean - Download go vendor modules.
- `gomodule_path` - path - Where is 'go.mod' located (need gomodule_packages).
- `jetbrains_packages` - boolean - Update internal ID.
- `keep_old` - boolean - Keep old ebuild versions.
- `no_auto_update` - boolean - Do not allow auto-updating of this package.
- `nodejs_packages` - boolean - Download nodejs node_modules.
- `nodejs_path` - path or list - Where is 'package.json' located (need nodejs_packages). In a list,
  the first entry is the directory with the main 'package.json' (an empty string selects the first
  'package.json' found), and the other entries are further directories under the first, relative
  to it and without `..`, where the package manager also installs, such as `["/app", "mobile"]`.
  Every `node_modules` directory that the installs create goes into the same archive.
- `nodejs_package_manager` - string - Package manager to use for Node.js packages [npm|pnpm|yarn]
  (defaults to npm)
- `nodejs_omit_dev` - boolean - Leave the development dependencies out of the `node_modules`
  archive (need nodejs_packages). Only for ebuilds that do not run a build step. Without a
  lockfile, livecheck also removes `devDependencies` from `package.json` before the install. npm
  and pnpm resolve development dependencies even when the install omits them, and an unpublished
  development dependency fails the update.
- `sha_source`- string - Url to get the sha value.
- `stable_version`- string - Regular expression to determine if it is a stable version.
- `sync_version` - string - Category and ebuild with version to sync.
- `transformation_function` - string - Function to use to transform the version string.
  Currently only `dotize` is supported. Others are for internal use.
- `type` - string - Only one `none`, `davinci`, `regex`, `directory`, `changelog`, `commit`,
  `repology` or `checksum`.

Use the pattern to adjust the version using a regular expression:

- `pattern_version` - string - The pattern string.
- `replace_version` - string - The replacement string.

Only when `type` is `regex`, `directory`, or `changelog`:

- `url` - URL of the document or directory listing to scan for versions. Required.

Example for `type` `changelog`:

```json
{
  "type": "changelog",
  "url": "https://raw.githubusercontent.com/standard/standard/refs/heads/master/CHANGELOG.md"
}
```

Only when `type` is `regex`:

- `regex` - string - The regular expression to use. Required.

Only when `type` is `repology`:

- `package` - string - The package to search in repology. Required.

## Hook directory

The hooks directory structure is subdivided into actions, currently `post` and `pre`. Within each
action directory there can be several scripts that are executed in order by name.

### Arguments

- Root portage directory, e.g. `/var/db/repos/gentoo`.
- Category and package name, e.g. `dev-lang/php`.
- Previous version, e.g. `8.2.32-r2`.
- New version, e.g. `8.2.33`.
- SHA hash of the old version. Optional.
- SHA hash of the new version. Optional.
- Date associated with the hash. Optional.

## Development use

### Creating new downloads

Rust dependency updates use the `crates` setting in a package's `livecheck.json`.
Choose `native` to download individual crates through Gentoo:

```json
{
  "crates": true,
  "crates_mode": "native"
}
```

Livecheck generates `CRATES` entries (`name@version`) from upstream `Cargo.lock`, places the list
before `inherit`, and adds `${CARGO_CRATE_URIS}` to `SRC_URI`. Existing `-crates.tar.xz` downloads
are removed. The ebuild must already inherit `cargo`, directly or through another eclass.
Portage downloads the crates and updates `Manifest`; Livecheck does not run `cargo vendor` or upload
an archive in native mode.

Choose `archive` to build a dependency archive:

```json
{
  "crates": true,
  "crates_mode": "archive"
}
```

Omitting `crates_mode` selects `archive` for compatibility. Both modes require upstream
`Cargo.toml` and `Cargo.lock`. Native mode supports crates.io dependencies only. Archive mode also
vendors Git dependencies, and the ebuild must then replace each Git source of `Cargo.lock` with the
`gentoo` directory source in the Cargo configuration. Local workspace packages are excluded from
downloads. Set `crates_path` when the Cargo project is in a source subdirectory.
Archive mode also requires Cargo and downloads dependencies with
`cargo vendor --locked --versioned-dirs`. A missing lock file aborts updates in both modes;
archive mode also rejects outdated lock files.

Configure the ebuild to fetch `${P}-crates.tar.xz` from your dist server instead of individual
`CARGO_CRATE_URIS`, and remove its old `CRATES` list. The generated archive uses
`cargo_home/gentoo/` under `WORKDIR`, as expected by `cargo_src_unpack`. Livecheck writes the archive
to `DISTDIR` using the same compression and optional GitHub upload helpers as other vendor archives.
Post-update hooks can upload the archive to a custom dist server.

There are 2 types of downloads: _file_ and _latest commit_ (currently only Git is supported) and
this is evident from the first download URL of the ebuild itself.

- To download a file, a search is performed by version/tag, and optionally you can include the
  commit of said version, including all the results in a list so that the highest one can be
  selected, according to the search criteria or limit.

- To locate the last commit of an ebuild, we need the SHA of the commit and the date. This is
  necessary to be able to adjust the name of the ebuild using
  the a.b.c_pYYYYMMDD version as a scheme. If a different SHA is detected the version is updated.

### Set up PYTHONPATH

As root, set the environment variable `PYTHONPATH` to include where the `livecheck` module is
located. Use `python -m livecheck` instead of `livecheck` to execute commands.

### With a virtualenv

Run `uv sync --all-groups --all-extras` to set up a virtualenv.

Fully copy `/etc/portage` to the root of your virtualenv. Then you must fix `make.profile`. Also
consider making changes in `repos.conf` if necessary.

Example:

```shell
. .venv/bin/activate
uv pip install keyrings-alt
sudo cp -R /etc/portage "${VIRTUAL_ENV}/etc/"
sudo chown -R "${USER}:" "${VIRTUAL_ENV}/etc/portage"
ln -sf "$(readlink -f /etc/portage/make.profile)" "${VIRTUAL_ENV}/etc/portage/make.profile"
```
