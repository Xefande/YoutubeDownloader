"""Hidden, temporary desktop profile checks."""
import gc
import tempfile
import tkinter as tk
import unittest
from pathlib import Path
from tkinter import ttk
from unittest.mock import patch

from yt_downloader import app_paths
from yt_downloader.ui import App


class AddProfileTests(unittest.TestCase):
    def setUp(self):
        self.addCleanup(gc.collect)
        self.addCleanup(lambda: setattr(self, "app", None))
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        path = Path(folder.name) / "legacy.json"
        isolated = patch.object(app_paths, "DEFAULT_CONFIG_PATH", path)
        isolated.start()
        self.addCleanup(isolated.stop)
        dialogs = patch("tkinter.messagebox._show", side_effect=AssertionError("Unexpected modal dialog"))
        dialogs.start()
        self.addCleanup(dialogs.stop)
        prompts = patch("tkinter.simpledialog.askstring", side_effect=AssertionError("Unexpected system prompt"))
        prompts.start()
        self.addCleanup(prompts.stop)
        initialize = tk.Toplevel.__init__

        def transparent(dialog, master=None, **kw):
            initialize(dialog, master, **kw)
            dialog.attributes("-alpha", 0.0)

        hidden = patch.object(tk.Toplevel, "__init__", transparent)
        hidden.start()
        self.addCleanup(hidden.stop)
        callbacks = patch.object(App, "report_callback_exception", side_effect=AssertionError("Tk callback failed"))
        callbacks.start()
        self.addCleanup(callbacks.stop)
        try:
            self.app = App(hidden=True, config_path=path)
        except tk.TclError as exc:
            if "display" in str(exc):
                self.skipTest(str(exc))
            raise
        self.addCleanup(self.app.destroy)
        accounts = patch.object(self.app.service.accounts, "details", return_value={"can_use": False})
        accounts.start()
        self.addCleanup(accounts.stop)
        self.app.withdraw()
        self.app.update_idletasks()

    @staticmethod
    def children(parent):
        for widget in parent.winfo_children():
            yield widget
            yield from AddProfileTests.children(widget)

    def button(self, parent, text):
        match, = [w for w in self.children(parent) if isinstance(w, ttk.Button) and w.cget("text") == text]
        return match

    def fields(self, top, action="Create profile"):
        widgets = list(self.children(top))
        name, = [w for w in widgets if isinstance(w, ttk.Entry)]
        labels = [w for w in widgets if isinstance(w, ttk.Label)]
        self.assertIn("Profile name", [label.cget("text") for label in labels])
        self.assertNotIn("ID", " ".join(label.cget("text") for label in labels))
        self.assertEqual(top.attributes("-alpha"), 0.0)
        return name, labels[-1], self.button(top, action), self.button(top, "Cancel")

    def test_dropdown_has_one_add_action_and_one_name_field(self):
        app = self.app
        self.assertFalse(any(isinstance(w, ttk.Button) and "Add profile" in w.cget("text")
                             for w in self.children(app)))
        self.assertEqual(app.profile_box["values"], ("default", "+ Add profile…"))
        app.profile_box.current(len(app.profile_ids))
        app.pick_profile()
        self.assertEqual(app.profile_box.get(), "default")
        top = app.grab_current()
        title, _, create, cancel = self.fields(top)
        self.assertTrue(title.bind("<Return>"))
        self.assertTrue(cancel.bind("<Return>"))
        self.assertTrue(top.bind("<Escape>"))
        title.insert(0, "  Saját zenék  ")
        create.invoke()
        self.assertEqual(app.profile, "sajat-zenek")
        self.assertEqual(app.profile_box.get(), "Saját zenék")
        self.assertEqual(app.display_name.get(), "Saját zenék")
        self.assertFalse(app.use_account.get())
        self.assertEqual(app.profile_ids, ["default", "sajat-zenek"])
        app.profile_box.current(0)
        app.pick_profile()
        self.assertEqual(app.profile, "default")
        self.assertEqual(app.display_name.get(), "default")

    def test_invalid_duplicate_cancel_and_conflicting_writer(self):
        app = self.app
        top = app.add_profile_dialog()
        title, error, create, cancel = self.fields(top)
        for value, message in (("", "Enter"), ("  ", "Enter"), ("deFAULT", "already exists"),
                               ("+ Add profile…", "command"), ("x" * 81, "80"), ("Bad\nname", "one line")):
            title.delete(0, "end")
            title.insert(0, value)
            create.invoke()
            self.assertIn(message, error.cget("text"))
            self.assertFalse(app.store.path.exists())
        title.delete(0, "end")
        title.insert(0, "Editor")
        self.assertFalse(error.cget("text"))
        app.store.execute("create_profile", {"name": "other", "revision": app.revision})
        before = app.store.path.read_bytes()
        create.invoke()
        self.assertIn("reload", error.cget("text"))
        self.assertEqual(title.get(), "Editor")
        cancel.invoke()
        self.assertFalse(top.winfo_exists())
        self.assertEqual(app.profile, "default")
        self.assertEqual(app.store.path.read_bytes(), before)

    def test_settings_add_and_cancel_restore_the_settings_grab(self):
        app = self.app
        settings = app.settings_window()
        self.assertIn("disabled", self.button(settings, "Delete profile").state())
        for action, submit in (("+ Add profile", "Create profile"), ("Copy profile", "Create copy")):
            self.button(settings, action).invoke()
            dialog = app.grab_current()
            self.assertIs(dialog.master, settings)
            title, _, _, cancel = self.fields(dialog, submit)
            title.insert(0, "Unsaved")
            cancel.invoke()
            self.assertIs(app.grab_current(), settings)
            self.assertFalse(app.store.path.exists())
        self.button(settings, "+ Add profile").invoke()
        title, _, create, _ = self.fields(app.grab_current())
        title.insert(0, "日本語")
        create.invoke()
        self.assertFalse(settings.winfo_exists())
        self.assertEqual(app.grab_current().title(), "Settings")
        self.assertEqual(app.profile, "profile")
        self.assertEqual(app.profile_box.get(), "日本語")

    def test_settings_copy_keeps_media_languages_and_separate_access(self):
        app = self.app
        app.store.execute("create_profile", {"name": "a", "display_name": "A", "revision": app.revision})
        app.load_profile("a")
        app.extra_languages = ["ja"]
        app.sync_languages()
        app.sub_lang_vars["ja"].set(True)
        app.var_subs.set(True)
        app.var_bitrate.set("5000")
        self.assertTrue(app._save_config_from_ui())
        before = app.store.read()[0]["profiles"]
        app.service.accounts.details.side_effect = lambda name: {"can_use": name == "a", "account_revision": "demo"}
        app.reload_identity()
        self.assertTrue(app.use_account.get())
        settings = app.settings_window()
        self.button(settings, "Copy profile").invoke()
        title, error, create, _ = self.fields(app.grab_current(), "Create copy")
        title.insert(0, "a")
        create.invoke()
        self.assertIn("already exists", error.cget("text"))
        title.delete(0, "end")
        title.insert(0, "Á")
        create.invoke()
        self.assertEqual(app.profile, "a-2")
        self.assertEqual(app.profile_box.get(), "Á")
        self.assertFalse(app.use_account.get())
        self.assertIsNone(app.account_revision)
        self.assertEqual(app.extra_languages, ["ja"])
        self.assertEqual(len(app.sub_lang_buttons), 9)
        after = app.store.read()[0]["profiles"]
        self.assertEqual(before, {k: after[k] for k in before})
        self.assertNotEqual(before["a"]["profile_instance_id"], after["a-2"]["profile_instance_id"])
        for field in ("extra_languages", "remembered_subtitles", "settings"):
            self.assertEqual(after["a-2"][field], before["a"][field])

    def test_rename_rejects_duplicate_and_never_changes_the_automation_name(self):
        app = self.app
        app.store.execute("create_profile", {"name": "ref_1", "display_name": "Desk", "revision": app.revision})
        self.assertTrue(app.load_profile("ref_1"))
        settings = app.settings_window()
        original = app.store.path.read_bytes()
        app.display_name.set(" DEFAULT ")
        self.button(settings, "Save").invoke()
        self.assertTrue(settings.winfo_exists())
        self.assertEqual(app.store.path.read_bytes(), original)
        self.assertTrue(any("already exists" in w.cget("text") for w in self.children(settings)
                            if isinstance(w, ttk.Label)))
        app.display_name.set("Updated name")
        self.button(settings, "Save").invoke()
        self.assertEqual(app.profile, "ref_1")
        self.assertEqual(app.profile_box.get(), "Updated name")
        self.assertEqual(app.store.execute("profile", {"name": "ref_1"})["display_name"], "Updated name")

    def test_delete_uses_saved_profile_name_and_protects_default(self):
        app = self.app
        app.store.execute("create_profile", {"name": "ref_1", "display_name": "Saját", "revision": app.revision})
        app.load_profile("ref_1")
        settings = app.settings_window()
        self.button(settings, "Delete profile").invoke()
        prompt = app.grab_current()
        self.assertFalse(any(isinstance(w, ttk.Entry) for w in self.children(prompt)))
        self.assertTrue(any("Saját" in w.cget("text") for w in self.children(prompt) if isinstance(w, ttk.Label)))
        self.button(prompt, "Cancel").invoke()
        self.assertEqual(app.profile, "ref_1")
        self.button(settings, "Delete profile").invoke()
        self.button(app.grab_current(), "Delete profile").invoke()
        self.assertEqual(app.profile_ids, ["default"])
        self.assertNotIn(b"ref_1", app.store.path.with_suffix(".json.bak").read_bytes())
        self.assertIsNone(app._delete_profile_dialog(app.grab_current()))

    def test_confirm_delete_clears_pending_grant_and_recovers_on_failed_write(self):
        app = self.app
        app.store.execute("create_profile", {"name": "desk", "revision": app.revision})
        app.load_profile("desk")
        instance = app._profile_instance
        accounts = app.service.accounts
        status = accounts.execute("account_status", {"profile": "desk"}, {"channel": "gui"})
        accounts.execute("account_connect", {"profile": "desk", "idempotency_key": "test-delete",
                         "account_revision": status["account_revision"]}, {"channel": "gui"})
        prompt = app._delete_profile_dialog(None)
        delete = self.button(prompt, "Delete profile")
        with patch.object(type(accounts.vault), "write", side_effect=OSError("test")):
            delete.invoke()
        self.assertIn(instance, accounts.vault.read())
        self.assertIn("desk", app.store.read()[0]["profiles"])
        delete.invoke()
        self.assertNotIn(instance, accounts.vault.read())
        self.assertEqual(app.profile_ids, ["default"])

    def test_changed_lock_invalidates_delete_confirmation(self):
        app = self.app
        app.store.execute("create_profile", {"name": "desk", "revision": app.revision})
        app.load_profile("desk")
        prompt = app._delete_profile_dialog(None)
        app.service.accounts.set_desktop_lock("desk", app._profile_instance, None)
        self.button(prompt, "Delete profile").invoke()
        self.assertIn("desk", app.store.read()[0]["profiles"])
        self.assertTrue(prompt.winfo_exists())

    def test_interrupted_delete_recovery_respects_the_published_profile(self):
        from yt_downloader.profile_store import locked
        app = self.app
        store, accounts = app.store, app.service.accounts
        store.execute("create_profile", {"name": "desk", "revision": app.revision})
        app.load_profile("desk")
        instance = app._profile_instance
        accounts.execute("account_status", {"profile": "desk"}, {"channel": "gui"})
        marker = store.home / "profiles.delete-pending"
        marker.write_text(instance, encoding="ascii")
        with locked(store.home):
            self.assertIn(instance, accounts.vault.read())
        self.assertFalse(marker.exists())
        with patch.object(type(accounts.vault), "write", side_effect=SystemExit), self.assertRaises(SystemExit):
            store.execute("delete_profile", {"name": "desk", "revision": app.revision},
                          confirmed_gui=(instance, None))
        self.assertTrue(marker.exists())
        self.assertNotIn("desk", store.read()[0]["profiles"])
        with locked(store.home):
            self.assertNotIn(instance, accounts.vault.read())
        self.assertFalse(marker.exists())

    def test_write_failure_or_busy_during_submit_preserves_draft(self):
        app = self.app
        title, error, create, _ = self.fields(app.add_profile_dialog())
        title.insert(0, "Retry")
        app.updating = True
        create.invoke()
        self.assertIn("Wait", error.cget("text"))
        app.updating = False
        with patch.object(app.store, "execute", side_effect=OSError("private detail")):
            create.invoke()
        self.assertIn("permissions", error.cget("text"))
        self.assertNotIn("private detail", error.cget("text"))
        self.assertEqual(title.get(), "Retry")
        self.assertFalse(app.store.path.exists())
        create.invoke()
        self.assertEqual(app.profile_box.get(), "Retry")

    def test_in_window_reload_cannot_change_an_open_copy_source(self):
        app = self.app
        title, error, create, _ = self.fields(app.add_profile_dialog(copy=True), "Create copy")
        title.insert(0, "My copy")
        app.store.execute("create_profile", {"name": "other", "revision": app.revision})
        self.assertTrue(app.load_profile("other"))
        original = app.store.path.read_bytes()
        create.invoke()
        self.assertIn("reload", error.cget("text"))
        self.assertEqual(title.get(), "My copy")
        self.assertEqual(app.store.path.read_bytes(), original)
        self.assertEqual(app.profile, "other")

    def test_unsaved_edits_and_busy_guard(self):
        app = self.app
        app.var_out.set("D:/draft")
        with patch("tkinter.messagebox.askyesnocancel", return_value=None) as prompt:
            app.profile_box.current(len(app.profile_ids))
            app.pick_profile()
            prompt.assert_called_once()
            self.assertEqual(app.profile_box.get(), "default")
            self.assertIsNone(app.grab_current())
            self.assertEqual(app.var_out.get(), "D:/draft")
            app.updating = True
            self.assertIsNone(app.add_profile_dialog())
            prompt.assert_called_once()
