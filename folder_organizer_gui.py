"""
folder_organizer_gui.py
------------------------
Folder Auto-Organizer - modern GUI (CustomTkinter)

Give it a folder path, choose which heuristic rules to apply, preview the
plan (dry run), then execute it. Includes an Undo button for the last run.

Install dependencies:
    pip install customtkinter

Run:
    python folder_organizer_gui.py

Requires organizer_core.py to be in the same folder.

Safety notes:
- Only ever touches files/folders inside the path you provide.
- Skips any folder that looks like an installed program or dev project
  (see organizer_core.is_protected_folder for the exact rules).
- Files are always MOVED, never deleted. Every run writes an undo log.
"""

import customtkinter as ctk
from tkinter import filedialog, messagebox
from pathlib import Path

from organizer_core import (
    build_plan, execute_plan, remove_empty_folders,
    list_undo_logs, undo_run,
)

ctk.set_appearance_mode("dark")
ctk.set_default_color_theme("blue")


class OrganizerApp(ctk.CTk):
    def __init__(self):
        super().__init__()
        self.title("Folder Auto-Organizer")
        self.geometry("760x640")
        self.minsize(680, 560)

        self.current_plan = []
        self.protected_folders = []

        self._build_layout()

    # ------------------------------------------------------------------
    def _build_layout(self):
        pad = {"padx": 16, "pady": 8}

        # --- Header ---
        header = ctk.CTkLabel(
            self, text="Folder Auto-Organizer",
            font=ctk.CTkFont(size=22, weight="bold")
        )
        header.pack(pady=(20, 0))

        subtitle = ctk.CTkLabel(
            self, text="Point it at a folder. It only ever touches files inside that folder.",
            font=ctk.CTkFont(size=12), text_color="gray60"
        )
        subtitle.pack(pady=(0, 10))

        # --- Folder picker ---
        folder_frame = ctk.CTkFrame(self)
        folder_frame.pack(fill="x", **pad)

        self.folder_var = ctk.StringVar()
        folder_entry = ctk.CTkEntry(
            folder_frame, textvariable=self.folder_var,
            placeholder_text="Choose a folder to organize...", height=36
        )
        folder_entry.pack(side="left", fill="x", expand=True, padx=(12, 8), pady=10)

        browse_btn = ctk.CTkButton(folder_frame, text="Browse", width=90, command=self.browse_folder)
        browse_btn.pack(side="left", padx=(0, 12), pady=10)

        # --- Rules ---
        rules_frame = ctk.CTkFrame(self)
        rules_frame.pack(fill="x", **pad)

        rules_title = ctk.CTkLabel(rules_frame, text="Rules", font=ctk.CTkFont(size=14, weight="bold"))
        rules_title.grid(row=0, column=0, columnspan=4, sticky="w", padx=12, pady=(10, 4))

        self.var_extension = ctk.BooleanVar(value=True)
        self.var_screenshots = ctk.BooleanVar(value=True)
        self.var_finance = ctk.BooleanVar(value=True)
        self.var_group_related = ctk.BooleanVar(value=True)
        self.var_large_files = ctk.BooleanVar(value=True)
        self.var_age_archive = ctk.BooleanVar(value=False)
        self.var_catch_all = ctk.BooleanVar(value=True)

        checks = [
            ("Sort by file type", self.var_extension),
            ("Detect screenshots", self.var_screenshots),
            ("Detect invoices/receipts", self.var_finance),
            ("Group related files (same name)", self.var_group_related),
            ("Flag large files", self.var_large_files),
            ("Archive old files", self.var_age_archive),
            ("Move leftovers to 'Other'", self.var_catch_all),
        ]
        for i, (label, var) in enumerate(checks):
            row = 1 + i // 2
            col = i % 2
            cb = ctk.CTkCheckBox(rules_frame, text=label, variable=var)
            cb.grid(row=row, column=col * 2, columnspan=2, sticky="w", padx=12, pady=4)

        # Thresholds row
        thresh_row = (1 + len(checks) // 2) + 1
        ctk.CTkLabel(rules_frame, text="Large file threshold (MB):").grid(
            row=thresh_row, column=0, sticky="w", padx=12, pady=(10, 10)
        )
        self.large_mb_var = ctk.StringVar(value="1024")
        ctk.CTkEntry(rules_frame, textvariable=self.large_mb_var, width=80).grid(
            row=thresh_row, column=1, sticky="w", pady=(10, 10)
        )

        ctk.CTkLabel(rules_frame, text="Archive files older than (days):").grid(
            row=thresh_row, column=2, sticky="w", padx=12, pady=(10, 10)
        )
        self.age_days_var = ctk.StringVar(value="90")
        ctk.CTkEntry(rules_frame, textvariable=self.age_days_var, width=80).grid(
            row=thresh_row, column=3, sticky="w", pady=(10, 10)
        )

        # --- Action buttons ---
        action_frame = ctk.CTkFrame(self, fg_color="transparent")
        action_frame.pack(fill="x", **pad)

        self.preview_btn = ctk.CTkButton(
            action_frame, text="Preview (Dry Run)", height=38, command=self.run_preview
        )
        self.preview_btn.pack(side="left", padx=(12, 8))

        self.execute_btn = ctk.CTkButton(
            action_frame, text="Organize Now", height=38, state="disabled",
            fg_color="#2fa572", hover_color="#248a5c", command=self.run_execute
        )
        self.execute_btn.pack(side="left", padx=8)

        self.cleanup_var = ctk.BooleanVar(value=True)
        cleanup_cb = ctk.CTkCheckBox(
            action_frame, text="Remove empty folders after", variable=self.cleanup_var
        )
        cleanup_cb.pack(side="left", padx=8)

        self.undo_btn = ctk.CTkButton(
            action_frame, text="Undo Last Run", height=38, fg_color="#b3491f",
            hover_color="#943c19", command=self.run_undo
        )
        self.undo_btn.pack(side="right", padx=(8, 12))

        # --- Results ---
        results_label = ctk.CTkLabel(self, text="Plan / Results", font=ctk.CTkFont(size=13, weight="bold"))
        results_label.pack(anchor="w", padx=20, pady=(6, 0))

        self.results_box = ctk.CTkTextbox(self, font=ctk.CTkFont(family="Consolas", size=12))
        self.results_box.pack(fill="both", expand=True, padx=16, pady=(4, 8))
        self.results_box.insert("1.0", "Choose a folder and click 'Preview (Dry Run)' to see what would happen.")
        self.results_box.configure(state="disabled")

        # --- Status bar ---
        self.status_var = ctk.StringVar(value="Idle")
        status_bar = ctk.CTkLabel(self, textvariable=self.status_var, text_color="gray60", anchor="w")
        status_bar.pack(fill="x", padx=20, pady=(0, 10))

    # ------------------------------------------------------------------
    def browse_folder(self):
        path = filedialog.askdirectory()
        if path:
            self.folder_var.set(path)

    def _get_rules(self):
        try:
            large_mb = float(self.large_mb_var.get())
        except ValueError:
            large_mb = 1024
        try:
            age_days = float(self.age_days_var.get())
        except ValueError:
            age_days = 90

        return {
            "extension_sort": self.var_extension.get(),
            "screenshots": self.var_screenshots.get(),
            "finance": self.var_finance.get(),
            "group_related": self.var_group_related.get(),
            "large_files": self.var_large_files.get(),
            "large_file_mb": large_mb,
            "age_archive": self.var_age_archive.get(),
            "age_days": age_days,
            "catch_all_other": self.var_catch_all.get(),
        }

    def _set_results_text(self, text):
        self.results_box.configure(state="normal")
        self.results_box.delete("1.0", "end")
        self.results_box.insert("1.0", text)
        self.results_box.configure(state="disabled")

    def _validate_folder(self):
        folder = self.folder_var.get().strip()
        if not folder:
            messagebox.showwarning("No folder", "Please choose a folder first.")
            return None
        path = Path(folder)
        if not path.exists() or not path.is_dir():
            messagebox.showerror("Invalid folder", "That folder doesn't exist.")
            return None
        return path

    # ------------------------------------------------------------------
    def run_preview(self):
        root = self._validate_folder()
        if root is None:
            return

        self.status_var.set("Scanning...")
        self.update_idletasks()

        rules = self._get_rules()
        plan, protected = build_plan(root, rules)
        self.current_plan = plan
        self.protected_folders = protected

        lines = []
        if protected:
            lines.append("PROTECTED FOLDERS (left alone - look like software/projects):")
            for p in protected:
                lines.append(f"   - {p.name}")
            lines.append("")

        if not plan:
            lines.append("No files matched the active rules. Nothing to do.")
        else:
            lines.append(f"PLANNED MOVES ({len(plan)} files):")
            for item in plan:
                rel_dest = item["dest"].relative_to(root)
                lines.append(f"   {item['source'].name}  ->  {rel_dest}   [{item['rule']}]")

        self._set_results_text("\n".join(lines))
        self.execute_btn.configure(state="normal" if plan else "disabled")
        self.status_var.set(f"Preview ready - {len(plan)} planned moves, {len(protected)} protected folders skipped.")

    def run_execute(self):
        root = self._validate_folder()
        if root is None or not self.current_plan:
            return

        confirm = messagebox.askyesno(
            "Confirm",
            f"Move {len(self.current_plan)} files inside:\n{root}\n\nContinue?"
        )
        if not confirm:
            return

        self.status_var.set("Organizing...")
        self.update_idletasks()

        executed, log_path = execute_plan(root, self.current_plan)

        removed = []
        if self.cleanup_var.get():
            protected_names = {p.name for p in self.protected_folders}
            removed = remove_empty_folders(root, protected_names)

        lines = [f"Done. Moved {len(executed)} files."]
        if log_path:
            lines.append(f"Undo log saved: {log_path.name}")
        if removed:
            lines.append(f"\nRemoved {len(removed)} empty folders:")
            for r in removed:
                lines.append(f"   - {r}")

        self._set_results_text("\n".join(lines))
        self.execute_btn.configure(state="disabled")
        self.current_plan = []
        self.status_var.set("Organizing complete.")

    def run_undo(self):
        root = self._validate_folder()
        if root is None:
            return

        logs = list_undo_logs(root)
        if not logs:
            messagebox.showinfo("Nothing to undo", "No previous run found for this folder.")
            return

        latest = logs[0]
        confirm = messagebox.askyesno(
            "Undo last run",
            f"This will reverse the most recent organize run:\n{latest.name}\n\nContinue?"
        )
        if not confirm:
            return

        reverted = undo_run(root, latest)
        self._set_results_text(f"Reverted {len(reverted)} files back to their original locations.")
        self.status_var.set("Undo complete.")


if __name__ == "__main__":
    app = OrganizerApp()
    app.mainloop()
