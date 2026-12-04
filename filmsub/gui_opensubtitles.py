"""Окно поиска и скачивания SRT."""
from __future__ import annotations

import queue
import re
import threading
import tkinter as tk
import webbrowser
from pathlib import Path
from tkinter import ttk

from .opensubtitles import PROFILE, Client, SubtitleSearchError, film_stem, save_subtitles, video_fps
from .translator import film_title_hint, film_year


class SearchDialog(tk.Toplevel):
    def __init__(self, parent, source, api_key, output_dir=""):
        super().__init__(parent)
        self.title('Английские субтитры · OpenSubtitles')
        self.transient(parent)
        self.minsize(690, 430)
        self.source = Path(source)
        self.saved = None
        self.output_dir = output_dir
        self.client = None
        self.results = []
        self.inbox = queue.Queue()
        stem = film_stem(self.source)
        year = film_year(str(stem) + '.mkv')
        name = film_title_hint(str(stem) + '.mkv')
        if year:
            name = re.sub(rf'[\s(]+{year}$', '', name).strip() or name
        self.name = tk.StringVar(value=name)
        self.year = tk.StringVar(value=str(year or ''))
        self.api_key = tk.StringVar(value=api_key)
        self.username = tk.StringVar()
        self.password = tk.StringVar()
        self.status = tk.StringVar(value=f'Фильм: {stem.name}')
        frame = ttk.Frame(self, padding=12)
        frame.pack(fill='both', expand=True)
        form = ttk.Frame(frame)
        form.pack(fill='x')
        form.columnconfigure(1, weight=1)
        for row, (label, variable, hide) in enumerate((
                ('Оригинальное название', self.name, False), ('Год', self.year, False),
                ('API-ключ OpenSubtitles', self.api_key, True),
                ('Имя пользователя (необязательно)', self.username, False),
                ('Пароль OpenSubtitles', self.password, True))):
            ttk.Label(form, text=label).grid(row=row, column=0, sticky='w', padx=(0, 10), pady=2)
            entry = ttk.Entry(form, textvariable=variable, show='•' if hide else '')
            entry.grid(row=row, column=1, sticky='ew', pady=2)
            if row == 0:
                entry.focus_set()
                entry.bind('<Return>', lambda _: self.search())
        ttk.Button(form, text='Получить API-ключ', command=lambda: webbrowser.open(PROFILE)).grid(
            row=2, column=2, padx=(8, 0))
        ttk.Label(form, text='Пароль используется только для входа в этом окне.').grid(
            row=5, column=1, columnspan=2, sticky='w', pady=2)
        self.search_btn = ttk.Button(frame, text='Найти', command=self.search)
        self.search_btn.pack(anchor='w', pady=6)
        results = ttk.Frame(frame)
        results.pack(fill='both', expand=True)
        cols = ('match', 'title', 'release', 'fps')
        self.table = ttk.Treeview(results, columns=cols, show='headings', selectmode='browse', height=8)
        for col, label, width in zip(cols, ('Подбор', 'Фильм', 'Релиз / файл', 'FPS'), (125, 155, 330, 60)):
            self.table.heading(col, text=label)
            self.table.column(col, width=width, stretch=col in {'title', 'release'})
        self.table.pack(side='left', fill='both', expand=True)
        scroll = ttk.Scrollbar(results, command=self.table.yview)
        scroll.pack(side='right', fill='y')
        self.table.configure(yscrollcommand=scroll.set)
        self.table.bind('<<TreeviewSelect>>', lambda _: self._update_download())
        ttk.Label(frame, textvariable=self.status, wraplength=650).pack(anchor='w', pady=8)
        buttons = ttk.Frame(frame)
        buttons.pack(fill='x')
        self.download_btn = ttk.Button(buttons, text='Скачать и добавить', command=self.download, state='disabled')
        self.download_btn.pack(side='left')
        self.close_btn = ttk.Button(buttons, text='Закрыть', command=self.destroy)
        self.close_btn.pack(side='right')
        self.busy = False
        self._poll_timer = self.after(100, self._poll)
        self.grab_set()

    def destroy(self):
        if self._poll_timer is not None:
            self.after_cancel(self._poll_timer)
        super().destroy()

    def _update_download(self):
        self.download_btn.configure(state='normal' if self.table.selection() and self.results and not self.busy
                                    else 'disabled')

    def _work(self, task, callback):
        self.busy = True
        self.search_btn.configure(state='disabled')
        self._update_download()

        def run():
            try:
                result = task()
            except SubtitleSearchError as exc:
                self.inbox.put((None, str(exc)))
            except PermissionError:
                self.inbox.put((None, 'Нет доступа к файлу или папке фильма.'))
            except (OSError, ValueError, TypeError, AttributeError):
                self.inbox.put((None, 'Не удалось прочитать файл или ответ OpenSubtitles.'))
            else:
                self.inbox.put((callback, result))

        threading.Thread(target=run, daemon=True).start()

    def _poll(self):
        self._poll_timer = None
        try:
            callback, result = self.inbox.get_nowait()
        except queue.Empty:
            pass
        else:
            self.busy = False
            self.search_btn.configure(state='normal')
            self._update_download()
            if callback is None:
                self.status.set(result)
            else:
                callback(result)
        if self.winfo_exists():
            self._poll_timer = self.after(100, self._poll)

    def search(self):
        if self.busy:
            return
        title, year, key = self.name.get().strip(), self.year.get().strip(), self.api_key.get().strip()
        username, password = self.username.get().strip(), self.password.get()
        if not title or not key:
            self.status.set('Введите оригинальное название и API-ключ OpenSubtitles.')
            return
        if year and (len(year) != 4 or not year.isascii() or not year.isdigit()):
            self.status.set('Укажите год четырьмя цифрами или оставьте поле пустым.')
            return
        if bool(username) != bool(password):
            self.status.set('Для входа заполните имя пользователя и пароль или оставьте оба поля пустыми.')
            return
        self.results = []
        self.client = None
        self.table.delete(*self.table.get_children())
        self.status.set('Определяю FPS и ищу английские субтитры…')

        def task():
            fps = video_fps(self.source)
            client = Client(key)
            if username:
                client.login(username, password)
            return client, fps, client.search(title, year, self.source, fps)

        self._work(task, self._show_results)

    def _show_results(self, result):
        self.client, fps, self.results = result
        for index, match in enumerate(self.results):
            if match.exact:
                tag = 'Тот же файл'
            elif fps is not None and match.fps is not None and abs(fps - match.fps) < 0.012:
                tag = 'Совпадает FPS'
            else:
                tag = 'По названию'
            release = match.release or match.filename
            if match.hearing_impaired:
                release += ' [SDH]'
            self.table.insert('', 'end', iid=str(index),
                              values=(tag, match.title, release, f'{match.fps:g}' if match.fps else '—'))
        if self.results:
            self.table.selection_set('0')
            self._update_download()
        video_rate = f'FPS фильма: {fps:.3f}. ' if fps else 'FPS фильма не определён. '
        message = (f'Найдено вариантов: {len(self.results)}. Совпадение FPS не гарантирует тот же монтаж.'
                   if self.results else 'Английские SRT не найдены. Проверьте название и год.')
        self.status.set(video_rate + message)

    def download(self):
        selected = self.table.selection()
        if self.busy or not selected or not self.results:
            return
        match = self.results[int(selected[0])]
        self.status.set('Скачиваю и проверяю SRT…')
        self._work(lambda: self.client.download(match.file_id), self._downloaded)

    def _downloaded(self, files):
        if len(files) == 1:
            self._save(files[0][1])
            return
        # Если в архиве несколько версий, пользователь видит их имена до записи.
        self.results = []
        self.table.delete(*self.table.get_children())
        for index, (name, _) in enumerate(files):
            self.table.insert('', 'end', iid=str(index), values=('Из архива', '', name, '—'))
        self.table.selection_set('0')
        self.status.set('В архиве несколько SRT. Выберите нужный файл.')
        self.download_btn.configure(state='normal', text='Добавить выбранный SRT',
                                    command=lambda: self._save_archive_choice(files))
        self.search_btn.configure(state='disabled')
        self.table.bind('<<TreeviewSelect>>', lambda _: self.download_btn.configure(
            state='normal' if self.table.selection() else 'disabled'))

    def _save_archive_choice(self, files):
        selection = self.table.selection()
        if selection:
            self._save(files[int(selection[0])][1])

    def _save(self, cues):
        try:
            self.saved = save_subtitles(self.source, cues, self.output_dir)
        except (OSError, SubtitleSearchError) as exc:
            self.status.set(f'Не удалось сохранить SRT: {exc}')
            return
        self.destroy()
