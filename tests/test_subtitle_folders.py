import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from filmsub.config import Settings, load_settings, path_key, remember_translation, save_settings
from filmsub.gui import App
from filmsub.opensubtitles import save_subtitles
from filmsub.review import Issue, ReviewResult, apply_fixes, find_english_for, variant_choices
from filmsub.srt import Cue, read_srt
from filmsub.translator import FileTranslator, find_sidecar_srt, output_path_for


class SubtitleFolderTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.movies = self.root / 'films'
        self.work = self.root / 'working'
        self.final = self.root / 'checked'
        for path in (self.movies, self.work, self.final):
            path.mkdir()
        self.movie = self.movies / 'Film.mkv'
        self.movie.touch()
        self.settings = Settings(subtitles_dir=str(self.work), reviewed_dir=str(self.final),
                                 analyze_film=False, use_glossary=False)

    def test_download_translate_review_and_reopen(self):
        en = save_subtitles(self.movie, [Cue(1000, 2500, 'I will be back.')], self.settings.subtitles_dir)
        self.settings.video_map[path_key(en)] = str(self.movie)
        self.assertEqual(en, self.work / 'Film.en.srt')
        self.assertEqual(find_sidecar_srt(str(self.movie), self.settings), path_key(en))

        def translate_batch(system, cues, *args):
            cues[0].ru = 'Я вернусь.'

        with patch('filmsub.translator.app_dir', return_value=str(self.root)), patch('filmsub.translator.ChatClient'):
            translator = FileTranslator(self.settings, Mock())
            with patch.object(translator, '_run_parallel', side_effect=translate_batch):
                result = translator.translate(str(en))
        ru = Path(result['output'])
        self.assertEqual(ru, self.work / 'Film.ru.srt')
        before = ru.read_bytes()

        review = ReviewResult(str(en), str(ru), 'test', [Issue(0, 'wording', 'minor', 'test', 'Я ещё вернусь.')])
        output, applied = apply_fixes(review, output_dir=self.settings.reviewed_dir)
        remember_translation(self.settings, output, str(en))
        self.assertEqual(Path(output), self.final / 'Film.ru.v2.srt')
        self.assertEqual(applied, 1)
        self.assertEqual(ru.read_bytes(), before)
        corrected = read_srt(output)[0]
        self.assertEqual((corrected.start_ms, corrected.end_ms, corrected.text), (1000, 2500, 'Я ещё вернусь.'))

        with patch('filmsub.config.app_dir', return_value=str(self.root)):
            save_settings(self.settings)
            restored = load_settings()
        self.assertEqual(find_english_for(output, restored), str(en))
        app = Mock()
        app._video_for.side_effect = lambda p, s: App._video_for(app, p, s)
        self.assertEqual(App._video_for(app, output, restored), str(self.movie))
        self.assertEqual(variant_choices(str(en), restored), [str(ru), output])
        self.assertEqual(list(self.movies.iterdir()), [self.movie])

        following, _ = apply_fixes(review, output_dir=restored.reviewed_dir)
        self.assertEqual(Path(following), self.final / 'Film.ru.v3.srt')

    def test_same_name_in_shared_folder_is_linked_to_the_right_movie(self):
        one = str(self.movies / 'Film.mkv')
        two = str(self.root / 'another' / 'Film.mkv')
        first = output_path_for(one, self.settings)
        remember_translation(self.settings, first, one)
        second = output_path_for(two, self.settings)
        self.assertNotEqual(first, second)
        self.assertEqual(Path(second).parent, self.work)
        self.assertEqual(output_path_for(one, self.settings), first)

    def test_blank_folders_keep_sidecar_locations(self):
        en = save_subtitles(self.movie, [Cue(1000, 2500, 'I will be back.')])
        self.assertEqual(en.parent, self.movies)
        self.assertEqual(output_path_for(str(en), Settings()), str(self.movies / 'Film.ru.srt'))


if __name__ == '__main__':
    unittest.main()
