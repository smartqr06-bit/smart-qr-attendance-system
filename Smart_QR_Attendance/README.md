# Smart QR Attendance Management System

A beginner-friendly, locally runnable Flask application for college attendance. It includes separate Student, Teacher, and protected Admin portals; short-lived dynamic QR codes; college GPS geofencing; email OTP; SQLite storage; attendance history; and CSV/PDF exports.

> **OTP setup:** You do not need to create an email account or edit `.env` to test the application locally. By default, when SMTP is not configured, OTPs are delivered to a localhost-only **Development Mailbox** at `/__dev/mailbox`. This simulates email delivery for local testing; it does not send messages to a real external inbox. To send actual emails to students, configure SMTP as described below.

## 1. Requirements

- Windows 10/11
- Python 3.10 or newer
- VS Code (recommended)
- Internet access for installing Python packages and loading the browser QR scanner library
- An SMTP email account only when you want OTPs delivered to real external inboxes (optional for local testing)

## 2. Open the project in VS Code and install everything

1. Extract the ZIP file.
2. In VS Code, choose **File → Open Folder** and open the extracted `Smart_QR_Attendance` folder itself (the folder containing `app.py` and `requirements.txt`).
3. Make sure Python 3.10 or newer is installed.
4. In File Explorer, double-click **`INSTALL_AND_RUN.bat`** inside the project folder. It will:
   - create the project-local `.venv` virtual environment if it does not exist;
   - install every package listed in `requirements.txt`;
   - verify the Flask, QR, image, signing, and ReportLab modules needed at runtime;
   - run isolated end-to-end smoke tests against a temporary database (the real attendance database is not modified);
   - start the Flask application only when all checks pass.
5. Open **http://127.0.0.1:5000** in your browser. Keep the black command window open while using the site. Press **Ctrl+C** in that window to stop the server.

You can also run the same setup from the VS Code terminal (PowerShell):

```powershell
.\INSTALL_AND_RUN.bat
```

### Fixing VS Code / Pylance missing-import warnings

The project includes `.vscode/settings.json`, which sets the recommended Windows interpreter to the project's own `.venv` environment. After `INSTALL_AND_RUN.bat` has completed for the first time:

1. In VS Code press **Ctrl+Shift+P**.
2. Run **Python: Select Interpreter**.
3. Select the interpreter whose path ends with `Smart_QR_Attendance\.venv\Scripts\python.exe`.
4. Run **Developer: Reload Window** from the same Command Palette.

The application reads simple `KEY=VALUE` entries in `.env` using Python's built-in libraries, so it does not import or require `python-dotenv`. PDF modules are loaded dynamically only when a PDF export is requested; this avoids false Pylance `reportlab.lib.*` source warnings when VS Code is pointed at a different Python interpreter. The actual `reportlab` package is still required at runtime and is installed by `requirements.txt`. Do not run `pip install dotenv` or `pip install reportlab.lib`. Use the project interpreter and `requirements.txt`. Run `verify_environment.py` with the selected interpreter to confirm every runtime dependency is present.

## 3. Email OTP behaviour (no setup required for local testing)

The default configuration is `OTP_DELIVERY_MODE=auto` and `APP_ENV=development`. When no SMTP credentials are present, OTP messages are placed in an in-memory local mailbox. On the OTP verification page, select **Open the local OTP mailbox**. This page is restricted to requests coming from the same computer and is not available in production mode. The six-digit code is not written in plaintext to SQLite or application logs. The local mailbox is cleared when the server restarts.

This local mailbox is a testing substitute, not a real email provider. To deliver messages to students' actual email inboxes through the configured sender account `smartqr06@gmail.com`:

1. In Google Account Security, enable **2-Step Verification** and create a NEW Google **App Password**. Do not use your normal Gmail password.
2. Because an earlier App Password was shared in chat, revoke that old App Password first. Never paste a replacement App Password into chat or send it to anyone.
3. Double-click **`CONFIGURE_GMAIL.bat`** in the project folder. Enter the NEW App Password in the masked prompt on your own computer. The script creates/updates the private local `.env` file, sets Gmail SMTP, and selects real SMTP OTP delivery. Existing unrelated `.env` settings are preserved.
4. Double-click **`INSTALL_AND_RUN.bat`** to start the application. OTPs for registration, student login, and password recovery will then be sent to the student's registered email address. Check Spam/Junk if a message is not visible.

The App Password is stored only in your local `.env` file, which is excluded from the project ZIP and `.gitignore`. Do not share `.env`, screenshots of it, or another App Password.

The application automatically creates and stores a random local signing key in `.secret_key`, so local QR/session signing works without manual secret setup. For production, provide a long private `SECRET_KEY`, set `APP_ENV=production`, set `OTP_DELIVERY_MODE=smtp`, and configure valid SMTP credentials through the hosting environment. Never commit `.env` or `.secret_key`.

## 4. Initialize and run

The database is created automatically the first time the application starts. You can also initialize it explicitly:

```powershell
.\.venv\Scripts\python.exe app.py --init-db
```

Then start the website (or simply double-click `INSTALL_AND_RUN.bat`):

```powershell
.\.venv\Scripts\python.exe app.py
```

Open this address in your browser:

**http://127.0.0.1:5000**

The application uses `database/attendance.db` by default. For compatibility, if an older `attendence.db` (or `attendance.db`) is already present in the project root, or `database/attendence.db` exists, the application reuses that file automatically. You can explicitly choose a database with `DATABASE_PATH` in `.env`. Initialization is additive: it creates missing tables and adds missing columns; it does not drop or recreate the database. Back up your database file before replacing application code or making major changes.

## 5. First-time Admin setup

The Admin portal is deliberately not linked from the public homepage.

You can create the first Admin from the local setup page or from the terminal:

**Local setup page**
1. While running on the same computer, open **http://127.0.0.1:5000/admin/setup**.
2. Create your own Admin ID and strong password. The setup page accepts local connections only.
3. After the first Admin exists, the setup URL is disabled (returns a not-found page).

**Terminal setup (also suitable for server setup)**
```powershell
.\.venv\Scripts\python.exe app.py --create-admin
```
The terminal prompts for an Admin ID and password without displaying the password as you type.

Then open **http://127.0.0.1:5000/login/admin** to sign in. There are no hard-coded default Admin credentials. Keep your Admin credentials safe.

## 6. Configure the institution

Sign in to the Admin portal and complete these steps:

1. Open **Subjects & Classes** and add the subjects and class/section names that teachers will select.
2. Open **Teachers**, add teacher accounts, and set an initial password. Only activated teachers appear in the Teacher Login selector. Deactivated accounts cannot log in; active sessions are stopped when a teacher is deactivated.
3. Open **GPS Settings** while physically at the college location you want to use as the reference point.
4. Select **Use This Device's Current Location** to fill latitude and longitude, review the values, set the radius (default: 15 metres), and save.
5. Share each teacher's login name and initial password securely. Teachers should change/receive a reset password through the Admin when needed.

## 7. Student workflow

1. Open **Student Registration** from the homepage.
2. Enter full name, course, roll number, email, and password.
3. The app generates a six-digit code. In local testing mode, open the Development Mailbox link on the OTP screen and enter that code. When SMTP is configured, the code is delivered to the registered email inbox instead.
4. Sign in using Student ID/Roll Number and password.
5. Enter the email OTP to complete login. The authenticated student session is not created until OTP verification succeeds.
6. Open **Scan Attendance QR**, allow camera and location access, then scan the current QR shown by the teacher.
7. View dashboard statistics and attendance history from the Student portal.

OTP settings: 6 digits, 5-minute expiry, 60-second resend cooldown, and a maximum of 5 incorrect attempts per OTP. Resending replaces the prior active code. OTP values are hashed in SQLite.

## 8. Teacher workflow

1. Open **Teacher Login** from the homepage.
2. Select the teacher name and enter the password created by the Admin.
3. From the dashboard, choose a subject and class/section, then start attendance.
4. Keep the session page open and display the QR code to students. The signed QR code refreshes every 15 seconds and each token expires after 15 seconds.
5. The live attendance list refreshes automatically.
6. Select **Stop Attendance Session** when the class is finished. Other teachers' sessions remain independent.
7. Open Teacher Reports to filter and export your attendance records as CSV or PDF.

## 9. GPS and camera behaviour

- During scanning, the student's browser requests location permission.
- The server verifies the signed QR token, active session, GPS coordinates, reported accuracy, allowed radius, and duplicate-attendance constraint.
- The default radius is 15 metres. Readings with accuracy worse than the configured/15-metre threshold are rejected.
- Location permission is mandatory. A missing/denied location, inaccurate reading, unconfigured college point, expired QR, stopped session, or duplicate scan is rejected.
- Browser GPS is not fully resistant to spoofing. Geofencing reduces proxy-attendance risk but cannot guarantee complete prevention.
- Camera and geolocation features require a secure browser context. `localhost` is allowed for local development. To access the website from other devices or deploy publicly, configure HTTPS and a secure server.
- The browser scanner library is loaded from a CDN. The scanning page needs internet access to load that library.

## 10. Reports

- Students can view personal attendance history.
- Teachers can filter and export their own session records.
- Admins can search/filter college records by student, roll number, teacher, subject, class/section, and date range.
- CSV is suitable for spreadsheets. PDF is formatted for printing.

## 11. Face Recognition future scope

Face Recognition is **not implemented** in this version. It is intentionally reserved as the only future feature. No non-functional Face Recognition button or placeholder control is included.

## 12. Database and safety notes

- SQLite file: `database/attendance.db`.
- Passwords are stored using Werkzeug password hashing. OTP values are also stored as hashes.
- Attendance has a database-level unique constraint on `(session_id, student_id)`.
- QR tokens are signed and time-limited; the QR contains only session information and a nonce.
- Role-protected routes, CSRF checks, input validation, and basic login/OTP throttling are included.
- Back up `database/attendance.db` before replacing project files. Do not delete the database to fix a code issue.
- If you already have an older database, keep a backup and test the new version against a copy first. This project uses additive schema updates, but older custom schemas may need a one-time field mapping.

## 13. Troubleshooting

**Pylance says `Import "dotenv"` could not be resolved**  
The current project version no longer imports `dotenv`; it reads `.env` using Python's standard library. Make sure you extracted the latest ZIP and replaced the old `app.py`. Search `app.py` for `from dotenv import load_dotenv` — that line should no longer exist. For other third-party imports, run `INSTALL_AND_RUN.bat`, select `.venv\Scripts\python.exe` using **Python: Select Interpreter**, and reload the VS Code window.

**Pylance still shows `Import "reportlab.lib..."` warnings in `app.py`**  
The updated `app.py` no longer has direct `reportlab.lib` imports; it loads those PDF modules dynamically when a PDF is exported. Confirm that you replaced `app.py` with the latest ZIP version. ReportLab itself remains a required runtime package and is installed by `INSTALL_AND_RUN.bat`. Run `verify_environment.py` to check it.

**`pip` or package installation fails**  
Check your internet connection and Python installation. Run `python --version` and `python -m pip --version`.

**OTP email is not received**  
For local testing without SMTP, open `/__dev/mailbox` on the same computer (or use the link on the OTP page). For real inbox delivery, check `.env`, SMTP host/port, App Password, 2-Step Verification, spam folder, and restart Flask after changing `.env`. A normal Gmail password is not an App Password.

**No teacher appears in the login list**  
Sign in as Admin and make sure the teacher account is activated.

**Subject/class dropdowns are empty**  
Add the required items from Admin → Subjects & Classes.

**GPS settings are missing**  
Set the college latitude and longitude in Admin → GPS Settings. Do not use a student's live location as the college reference.

**Camera scanner library unavailable**  
Check internet access, reload the scanner page, and ensure your browser supports camera access. You can use `localhost` for development; remote devices require HTTPS.

**Camera or GPS permission denied**  
Allow camera and location access in the browser's site settings, then reload the page.

**GPS accuracy is too low**  
Enable device location services, move to an open area, wait for a more accurate reading, and retry. GPS may be less accurate indoors.

**Admin setup URL shows not found**  
An Admin account already exists. Sign in at `/login/admin` instead.

**Port 5000 is already in use**  
Close the other application or set another port before running, for example in PowerShell: `$env:PORT=5001; .\.venv\Scripts\python.exe app.py`.

## 14. Public deployment checklist

- Use HTTPS and set `SESSION_COOKIE_SECURE=true`.
- Generate a long, random `SECRET_KEY` and keep it private.
- Configure SMTP secrets through the deployment platform's environment-variable settings.
- Use a production WSGI server (for example, Waitress on Windows or Gunicorn on Linux) rather than Flask's development server.
- Restrict database/file access and create regular backups.
- Review privacy notices and student consent before enabling location-based attendance.
- Browser geofencing alone is not a tamper-proof location attestation system.
