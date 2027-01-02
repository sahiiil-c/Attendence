# Annotation Guide Dashboard (latest)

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
- v-latest: Sample image column removed, green/red key in the top bar, compact Sr No/Class columns, large full-ratio images with the description on the right, default view 85%.
- Sticky Sr No / Class ID / Class columns, welcome guide for new interns (hidden after "Got it"), 70/85/100% page-size switch, "Click to enlarge" hint, print-friendly layout.
- Copy data between sheets: "Copy data from an existing sheet" when creating a sheet, "Copy from sheet" on any row, and "+ Add class from another sheet". Images are duplicated, so sheets stay independent.
- Class editing: pencil button beside each Class ID (edit ID + name), new classes via dialog with own ID, duplicate IDs blocked. Default editor login: annotation / 12345678 (change under Account).
- Every image in How to annotate / How NOT to annotate has its own editable description.
  The "Overall description" box stays for general knowledge.
- Click any image to zoom: mouse wheel, + / - buttons, drag to move, double-click, arrows for next image.
- "+" tab: new sheet -> choose which of the 19 classes it should contain.
- Download Excel asks for a file name.
- Bottom tabs for sheets (UBI, SBI ...), double-click to rename, x to delete.
- Right-hand Instructions pop-up (editable per sheet).
