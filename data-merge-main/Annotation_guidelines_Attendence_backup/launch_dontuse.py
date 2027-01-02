
"""Unified WorkSuite launcher: welcome page + mounted project dashboards."""
import os
import importlib.util
from flask import Flask, render_template
from werkzeug.middleware.dispatcher import DispatcherMiddleware
from werkzeug.serving import run_simple

BASE_DIR = os.path.dirname(os.path.abspath(__file__))

def load_app(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.app

attendance_app = load_app("worksuite_attendance", os.path.join(BASE_DIR, "attendance", "app.py"))
annotation_app = load_app(
    "worksuite_annotation",
    os.path.join(
        BASE_DIR,
        "annotation_dashboard",
        "app.py"
    )
)

home = Flask("worksuite_home", template_folder=os.path.join(BASE_DIR, "templates"),
             static_folder=os.path.join(BASE_DIR, "static"))
home.secret_key = os.environ.get("HOME_SECRET_KEY", os.environ.get("SECRET_KEY", "worksuite-home-change-me"))

@home.get("/")
def index():
    return render_template("home.html")

application = DispatcherMiddleware(home, {
    "/attendance": attendance_app,
    "/annotation": annotation_app,
})

if __name__ == "__main__":
    port = int(os.environ.get("PORT", "1000"))
    print("\nWorkSuite is starting...")
    print("Welcome page:          http://172.31.11.46:%d/" % port)
    print("Attendance dashboard:  http://172.31.11.46:%d/attendance/" % port)
    print("Annotation dashboard:  http://172.31.11.46:%d/annotation/" % port)
    print("Press Ctrl+C to stop.\n")
    run_simple("172.31.11.46", port, application, use_reloader=False, threaded=True)
