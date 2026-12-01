
import subprocess
import sys
import time
import webbrowser
import urllib.request

URL = "http://127.0.0.1:5000"

print("Starting AI Resume Screening...")

server = subprocess.Popen([sys.executable, "app.py"])

print("Waiting for Flask server in VS Code terminal...")

try:
    while True:
        try:
            with urllib.request.urlopen(URL, timeout=2) as response:
                if response.status < 500:
                    break
        except Exception:
            pass

        if server.poll() is not None:
            print("Flask stopped. Check the error above.")
            sys.exit(1)

        time.sleep(2)

    print("Opening AI Resume Screening in your browser...")
    webbrowser.open(URL)

    server.wait()

except KeyboardInterrupt:
    server.terminate()
    print("\nAI Resume Screening stopped.")
