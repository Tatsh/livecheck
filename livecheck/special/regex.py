"""Special regular expression handling."""
from __future__ import annotations

from typing import TYPE_CHECKING
import logging
import re

from defusedxml import ElementTree as ET  # ruff:ignore[camel-case-imported-as-acronym]

from livecheck.constants import RSS_NS
from livecheck.utils import get_content, is_sha
from livecheck.utils.portage import catpkg_catpkgsplit, get_last_version

if TYPE_CHECKING:
    from livecheck.settings_model import LivecheckSettings

__all__ = ('get_latest_regex_package',)

logger = logging.getLogger(__name__)


async def get_latest_regex_package(ebuild: str, url: str, regex: str,
                                   settings: LivecheckSettings) -> tuple[str, str, str]:
    """
    Get the latest version of a package using a regular expression.

    Parameters
    ----------
    ebuild : str
        Ebuild atom string.
    url : str
        URL to fetch and scan.
    regex : str
        Regular expression for version or commit extraction.
    settings : LivecheckSettings
        Livecheck settings for HTTP behaviour.

    Returns
    -------
    tuple[str, str, str]
        Version or commit hash, optional hash date, and URL.
    """
    _, _, _, ebuild_version = catpkg_catpkgsplit(ebuild)

    # Get custom request parameters from settings
    catpkg = catpkg_catpkgsplit(ebuild)[0]
    headers = settings.request_headers.get(catpkg, {})
    params = settings.request_params.get(catpkg, {})
    method = settings.request_method.get(catpkg, 'GET')
    data = settings.request_data.get(catpkg, {})
    multiline = settings.regex_multiline.get(catpkg, False)

    if not (r := await get_content(url, headers=headers, params=params, method=method, data=data)):
        return '', '', ''

    results: list[dict[str, str]] = []
    # Use re.MULTILINE if multiline flag is set.
    regex_flags = re.MULTILINE if multiline else 0
    text = r.text or ''
    for result in re.findall(regex, text, flags=regex_flags):
        if is_sha(result) and not results:
            logger.info('Found commit hash %s in %s.', result, url)
            hash_date = ''
            try:
                updated_el = ET.fromstring(text).find('entry/updated', RSS_NS)
            except ET.ParseError:
                logger.debug('Ignoring XML parse error (URL: %s).', url)
                continue
            if updated_el is None or updated_el.text is None:
                continue
            if re.search(r'(2[0-9]{7})', ebuild_version):
                hash_date = updated_el.text.split('T')[0].replace('-', '')
                logger.debug('Using updated date %s for commit %s.', hash_date, result)
            return result, hash_date, url
        results.append({'tag': result})

    if last_version := get_last_version(results, '', ebuild, settings):
        return last_version['version'], '', ''

    return '', '', ''
