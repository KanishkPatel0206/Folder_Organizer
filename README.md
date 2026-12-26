# Folder Organizer

Tidies a messy folder, such as Downloads, by moving files into sensible subfolders. You see the full plan first, and you can undo the last run.

## Run it

```bash
git clone https://github.com/KanishkPatel0206/Folder_Organizer.git
cd Folder_Organizer
pip install customtkinter
python folder_organizer_gui.py
```

Choose a folder, pick the rules, preview the plan, then run it.

## Example

| Before | After |
|---|---|
| `photo.jpg` | `Images/photo.jpg` |
| `song.mp3` | `Audio/song.mp3` |
| `notes.txt` | `Documents/Text/notes.txt` |
| `invoice_march.pdf` | `Finance/invoice_march.pdf` |
| `Screenshot 2026.png` | `Screenshots/Screenshot 2026.png` |
| `App/app.exe`, `App/lib.dll` | Left alone, because it looks like an installed program |

There are also rules for very large files, old files and files that belong together.

## Safety

- It only touches files inside the folder you choose.
- Files are moved, never deleted.
- It skips folders that look like installed programs or code projects.
- Every run saves a log, which the Undo button uses.

## Files

- `organizer_core.py`: the rules, the plan, the moves and undo
- `folder_organizer_gui.py`: the window
