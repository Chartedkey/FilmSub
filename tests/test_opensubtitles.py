import io
import json
import tempfile
import unittest
import urllib.parse
import zipfile
from pathlib import Path
from unittest.mock import Mock

from filmsub.opensubtitles import Client, SubtitleSearchError, movie_hash, save_subtitles, subtitle_files
from filmsub.srt import read_srt

SRT = b"1\n00:00:01,000 --> 00:00:03,000\nHello.\n"


def listing(identifier, *, exact=False, fps=None, language='en'):
    return {'attributes': {'language': language, 'fps': fps, 'moviehash_match': exact,
                           'release': 'Film.2000.DVDRip', 'feature_details': {'title': 'Film', 'year': 2000},
                           'files': [{'file_id': identifier, 'file_name': 'Film.srt'}]}}


class OpenSubtitlesTests(unittest.TestCase):
    def test_hash_and_search_rank(self):
        with tempfile.TemporaryDirectory() as tmp:
            movie = Path(tmp) / 'Film.2000.DVDRip.mkv'
            movie.write_bytes(b'\0' * (2 * 65536) + b'\x01' + b'\0' * 7)
            self.assertEqual(movie_hash(movie), '0000000000020009')
            client = Client('example')
            client._request = Mock(side_effect=[
                {'data': [listing(10, exact=True), listing(12)]},
                {'data': [listing(20, fps=24), listing(30, fps=25), listing(99, language='es'),
                          listing(10, exact=False)]},
            ])
            self.assertEqual([m.file_id for m in client.search('Film', '2000', movie, 25)], [10, 30, 20])
            first, second = [urllib.parse.parse_qs(url.split('?')[1])
                             for (url,), _ in client._request.call_args_list]
            self.assertEqual(first['moviehash'], ['0000000000020009'])
            self.assertEqual(second['query'], ['Film'])
            self.assertEqual(second['year'], ['2000'])
            self.assertEqual(first['languages'], second['languages'])

    def test_download_unpacks_and_does_not_send_credentials_to_cdn(self):
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, 'w') as archive:
            archive.writestr('../nested/English.SRT', SRT)
            archive.writestr('unrelated.exe', b'ignored')
        client = Client('private')
        client.headers['Authorization'] = 'Bearer private'
        client._request = Mock(return_value={'link': 'https://dl.opensubtitles.com/signed'})
        client.opener = Mock()
        client.opener.open.return_value = io.BytesIO(buffer.getvalue())
        files = client.download(123)
        client._request.assert_called_once_with('/download', {'file_id': 123})
        request = client.opener.open.call_args.args[0]
        self.assertIsNone(request.get_header('Api-key'))
        self.assertIsNone(request.get_header('Authorization'))
        self.assertEqual([(name, cues[0].text) for name, cues in files], [('English.SRT', 'Hello.')])

    def test_invalid_download_and_untrusted_host(self):
        with self.assertRaises(SubtitleSearchError):
            subtitle_files(b'<html>Error</html>')
        client = Client('example')
        client.opener = Mock()
        client._request = Mock(return_value={'link': 'https://opensubtitles.com.example.org/sub.srt'})
        with self.assertRaises(SubtitleSearchError):
            client.download(123)
        client.opener.open.assert_not_called()

    def test_save_next_to_video_or_in_disc_root_without_overwrite(self):
        _, cues = subtitle_files(SRT)[0]
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            movie = folder / 'Film.mkv'
            original = folder / 'Film.en.srt'
            original.write_bytes(b'keep')
            downloaded = save_subtitles(movie, cues)
            self.assertEqual(original.read_bytes(), b'keep')
            self.assertEqual(read_srt(str(downloaded))[0].start_ms, 1000)
            disc = folder / 'Example' / 'BDMV'
            disc.mkdir(parents=True)
            self.assertEqual(save_subtitles(disc, cues), disc.parent / 'Example.en.srt')


if __name__ == '__main__':
    unittest.main()
