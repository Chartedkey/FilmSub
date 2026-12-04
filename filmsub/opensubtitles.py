"""Поиск английских SRT через OpenSubtitles REST API."""
from __future__ import annotations

import gzip
import io
import json
import math
import re
import shutil
import struct
import subprocess
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path

from . import __version__
from .disc import disc_folder, main_feature
from .srt import build_srt, decode_bytes, parse_srt

API = 'https://api.opensubtitles.com/api/v1'
PROFILE = 'https://www.opensubtitles.com/en/consumers'
MAX_DOWNLOAD = 8 * 1024 * 1024


class SubtitleSearchError(Exception):
    pass


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


@dataclass(frozen=True)
class Match:
    file_id: int
    filename: str
    release: str
    title: str
    exact: bool
    fps: float | None
    hearing_impaired: bool
    downloads: int


def movie_hash(path: Path) -> str | None:
    block = 65536
    with path.open('rb') as stream:
        size = stream.seek(0, 2)
        if size < 2 * block:
            return None
        stream.seek(0)
        first = stream.read(block)
        stream.seek(-block, 2)
        last = stream.read(block)
    if len(first) != block or len(last) != block:
        return None
    total = size + sum(word for (word,) in struct.iter_unpack('<Q', first + last))
    return f'{total & ((1 << 64) - 1):016x}'


def video_fps(path: Path) -> float | None:
    from .embedded import media_tools
    try:
        probe = shutil.which('ffprobe')
        if not probe:
            tools = media_tools()
            probe = tools[1] if tools else None
        if not probe:
            return None
        if path.is_dir():
            _, clips = main_feature(str(path))
            path = clips[0][0]
        result = subprocess.run([probe, '-v', 'error', '-select_streams', 'v:0', '-show_entries',
                                 'stream=avg_frame_rate,r_frame_rate', '-of', 'json', str(path)],
                                capture_output=True, timeout=12,
                                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        rates = json.loads(result.stdout)['streams'][0]
        for field in ('avg_frame_rate', 'r_frame_rate'):
            rate = rates.get(field)
            if rate and rate != '0/0':
                fps = float(Fraction(rate))
                if fps > 0:
                    return fps
    except (OSError, ValueError, ZeroDivisionError, KeyError, IndexError, subprocess.SubprocessError):
        pass
    return None


def _tokens(name):
    return set(re.findall(r'[a-z0-9]+', name.lower()))


def rank(matches, video_name, fps):
    source = _tokens(video_name)

    def score(match):
        same_fps = fps is not None and match.fps is not None and abs(fps - match.fps) < 0.012
        tokens = _tokens(match.release or match.filename)
        overlap = len(tokens & source) / max(1, len(tokens | source))
        return match.exact, same_fps, overlap, not match.hearing_impaired, match.downloads
    return sorted(matches, key=score, reverse=True)


def parse_matches(payload, hash_search=False):
    for item in payload.get('data', []):
        attrs = item.get('attributes', {})
        if attrs.get('language') != 'en' or attrs.get('foreign_parts_only'):
            continue
        raw_fps = attrs.get('fps')
        try:
            fps = float(raw_fps)
            if not math.isfinite(fps) or fps <= 0:
                fps = None
        except (TypeError, ValueError):
            fps = None
        details = attrs.get('feature_details') or {}
        title = str(details.get('title') or '')
        if details.get('year'):
            title += f" ({details['year']})"
        for file in attrs.get('files') or []:
            file_id = file.get('file_id')
            name = str(file.get('file_name') or '')
            if type(file_id) is not int or file_id <= 0:
                continue
            if Path(name).suffix.lower() not in {'', '.srt', '.zip', '.gz'}:
                continue
            yield Match(file_id, name, str(attrs.get('release') or ''), title.strip(),
                        hash_search and attrs.get('moviehash_match') is True, fps,
                        bool(attrs.get('hearing_impaired')), int(attrs.get('download_count') or 0))


def _read_limited(stream):
    data = stream.read(MAX_DOWNLOAD + 1)
    if len(data) > MAX_DOWNLOAD:
        raise SubtitleSearchError('Файл субтитров превышает допустимый размер.')
    return data


def subtitle_files(data: bytes):
    """Читает только SRT из архива, без записи путей из ZIP на диск."""
    try:
        if zipfile.is_zipfile(io.BytesIO(data)):
            with zipfile.ZipFile(io.BytesIO(data)) as archive:
                entries = [i for i in archive.infolist() if not i.is_dir()
                           and Path(i.filename).suffix.lower() == '.srt'
                           and not i.filename.startswith('__MACOSX/')]
                if len(entries) > 30 or sum(i.file_size for i in entries) > MAX_DOWNLOAD:
                    raise SubtitleSearchError('В архиве слишком много данных субтитров.')
                files = []
                for entry in entries:
                    with archive.open(entry) as stream:
                        files.append((entry.filename.replace('\\', '/').rsplit('/', 1)[-1], _read_limited(stream)))
        elif data.startswith(b'\x1f\x8b'):
            with gzip.GzipFile(fileobj=io.BytesIO(data)) as stream:
                files = [('Субтитры.srt', _read_limited(stream))]
        else:
            files = [('Субтитры.srt', data)]
    except (OSError, EOFError, zipfile.BadZipFile, RuntimeError) as exc:
        raise SubtitleSearchError('Не удалось прочитать архив субтитров.') from exc
    result = [(name, cues) for name, raw in files if (cues := parse_srt(decode_bytes(raw)))]
    if not result:
        raise SubtitleSearchError('В скачанном файле нет читаемых субтитров SRT.')
    return result


def film_stem(source: Path) -> Path:
    folder = disc_folder(str(source))
    return folder.parent if folder else source.with_suffix('')


def save_subtitles(source: Path, cues, output_dir: str = "") -> Path:
    stem = film_stem(source)
    # У диска SRT лежит в корне, рядом с BDMV / VIDEO_TS.
    directory = Path(output_dir) if output_dir else (stem if source.is_dir() else stem.parent)
    name = stem.name
    content = build_srt(cues, use_translation=False).replace('\n', '\r\n').encode('utf-8-sig')
    for number in range(1, 1000):
        suffix = '' if number == 1 else f'.opensubtitles-{number}'
        path = directory / f'{name}{suffix}.en.srt'
        try:
            with path.open('xb') as stream:
                try:
                    stream.write(content)
                except OSError:
                    stream.close()
                    path.unlink(missing_ok=True)
                    raise
            return path
        except FileExistsError:
            continue
    raise SubtitleSearchError('Слишком много скачанных вариантов рядом с фильмом.')


class Client:
    def __init__(self, api_key):
        self.headers = {'Api-Key': api_key.strip(), 'User-Agent': f'FilmSub v{__version__}',
                        'Accept': 'application/json'}
        self.base = API
        self.opener = urllib.request.build_opener(NoRedirect())

    def _request(self, path, body=None):
        headers = dict(self.headers)
        if body is not None:
            headers['Content-Type'] = 'application/json'
        request = urllib.request.Request(self.base + path, headers=headers,
                                         data=json.dumps(body).encode() if body is not None else None)
        try:
            with self.opener.open(request, timeout=20) as response:
                return json.loads(_read_limited(response))
        except urllib.error.HTTPError as exc:
            hints = {401: 'Проверьте API-ключ или данные входа OpenSubtitles.',
                     403: 'OpenSubtitles отклонил запрос. Проверьте API-ключ и доступ аккаунта.',
                     406: 'Достигнут лимит скачиваний OpenSubtitles.',
                     429: 'Слишком много запросов OpenSubtitles. Повторите позже.'}
            exc.close()
            raise SubtitleSearchError(hints.get(exc.code, f'Ошибка OpenSubtitles (HTTP {exc.code}).')) from None
        except (OSError, ValueError):
            raise SubtitleSearchError('OpenSubtitles недоступен или вернул некорректный ответ.') from None

    def login(self, username, password):
        result = self._request('/login', {'username': username, 'password': password})
        token = result.get('token')
        if not isinstance(token, str) or not token:
            raise SubtitleSearchError('OpenSubtitles не выдал токен входа.')
        base = result.get('base_url')
        if base in {'api.opensubtitles.com', 'vip-api.opensubtitles.com'}:
            self.base = f'https://{base}/api/v1'
        self.headers['Authorization'] = f'Bearer {token}'

    def search(self, title, year, source: Path, fps):
        found = {}
        common = {'languages': 'en', 'foreign_parts_only': 'exclude'}
        if source.is_file() and (hash_value := movie_hash(source)):
            params = dict(common, moviehash=hash_value, moviebytesize=source.stat().st_size)
            for match in parse_matches(self._request('/subtitles?' + urllib.parse.urlencode(params)), True):
                if match.exact:
                    found[match.file_id] = match
        params = dict(common, query=title)
        if year:
            params['year'] = year
        try:
            for match in parse_matches(self._request('/subtitles?' + urllib.parse.urlencode(params))):
                found.setdefault(match.file_id, match)
        except SubtitleSearchError:
            if not found:
                raise
        return rank(found.values(), film_stem(source).name, fps)

    def download(self, file_id):
        result = self._request('/download', {'file_id': file_id})
        link = result.get('link', '')
        url = urllib.parse.urlsplit(link)
        host = url.hostname or ''
        if (url.scheme != 'https' or not (host == 'opensubtitles.com' or host.endswith('.opensubtitles.com'))
                or url.username or url.password or url.port not in {None, 443}):
            raise SubtitleSearchError('OpenSubtitles вернул неожиданный адрес скачивания.')
        request = urllib.request.Request(link, headers={'User-Agent': self.headers['User-Agent']})
        try:
            with self.opener.open(request, timeout=25) as response:
                return subtitle_files(_read_limited(response))
        except OSError:
            raise SubtitleSearchError('Не удалось скачать SRT. Проверьте соединение и лимит скачиваний.') from None
