
import sys
import subprocess
import time
from datetime import datetime

def main():
    """
    A watchdog script that monitors and automatically restarts the main 
    SuperPOS application if it crashes.
    """
    # The command to run the main application.
    # Using sys.executable ensures we use the same Python interpreter (e.g., from the venv).
    command = [sys.executable, "main.py"]
    
    while True:
        print(f"[{datetime.now().isoformat()}] Starting SuperPOS application...")
        
        # Launch the application as a subprocess
        try:
            process = subprocess.Popen(command)
        except FileNotFoundError:
            print("[CRITICAL] Error: 'main.py' not found. Make sure you are running this from the project root directory.")
            break
        except Exception as e:
            print(f"[CRITICAL] Failed to launch application: {e}")
            break
            
        # Wait for the process to terminate
        process.wait()
        
        # Check the exit code
        if process.returncode == 0:
            # --- Graceful Exit ---
            print(f"[{datetime.now().isoformat()}] Application exited gracefully (code 0). Not restarting.")
            break
        else:
            # --- Unexpected Exit / Crash ---
            print(f"[{datetime.now().isoformat()}] WARNING: Application crashed or exited unexpectedly with code {process.returncode}.")
            print("Restarting in 2 seconds...")
            time.sleep(2)

if __name__ == "__main__":
    main()
