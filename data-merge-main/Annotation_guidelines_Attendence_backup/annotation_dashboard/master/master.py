import sys
from pathlib import Path
from werkzeug.middleware.dispatcher import DispatcherMiddleware
from werkzeug.serving import run_simple

# Ensure both project directories are on the Python path
ROOT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT_DIR / "annotation_dashboard"))
sys.path.insert(0, str(ROOT_DIR / "attendance"))

# Import the Flask application instances
from annotation_dashboard.app import app as dashboard_app
from attendance.app import app as attendance_app

# Combine both apps:
# - Dashboard runs at "/"
# - Attendance runs under "/attendance"
application = DispatcherMiddleware(dashboard_app, {
    '/attendance': attendance_app
})

if __name__ == '__main__':
    print("==================================================")
    print(" Unified App Running:")
    print(" • Dashboard:   http://127.0.0.1:5000/")
    print(" • Attendance:  http://127.0.0.1:5000/attendance")
    print("==================================================")
    run_simple('127.0.0.1', 5000, application, use_reloader=True, use_debugger=True)
    