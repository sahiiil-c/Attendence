# Annotation Guide Dashboard (v3)

Run
    pip install -r requirements.txt
    python app.py

Pages
- http://127.0.0.1:5000          Intern page (read only, opens by default)
- http://127.0.0.1:5000/editor   Editor page (asks for ID + password)

First time: open /editor (or click "Editor login"). Because no account exists yet, the page asks you
to CREATE your editor ID and password. After that it is a normal login.
Change them later with the "Account" button. Forgot them? Stop the app, delete auth.json, start again,
and you will be asked to create a new ID/password. Your data is not touched.

Features
- Class ID column (master IDs 0-18; click an ID in editor mode to change it).
- Every image in How to annotate / How NOT to annotate has its own editable description.
  The "Overall description" box stays for general knowledge.
- Click any image to zoom: mouse wheel, + / - buttons, drag to move, double-click, arrows for next image.
- "+" tab: new sheet -> choose which of the 19 classes it should contain.
- Download Excel asks for a file name.
- Bottom tabs for sheets (UBI, SBI ...), double-click to rename, x to delete.
- Right-hand Instructions pop-up (editable per sheet).
