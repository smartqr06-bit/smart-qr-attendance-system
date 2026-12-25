# Manual Testing Checklist

Complete these checks on the computer/browser where the application is running. Use test student and teacher accounts rather than real student data during initial testing.

## Student

- [ ] Register a new student with a unique roll number and email.
- [ ] Confirm that a six-digit OTP arrives by email.
- [ ] Confirm registration does not finish before OTP verification.
- [ ] Try an incorrect OTP and confirm the attempt count decreases.
- [ ] Wait for the resend cooldown and test Resend OTP.
- [ ] Confirm the older code no longer verifies after a new code is sent.
- [ ] Sign in with roll number and password.
- [ ] Confirm login requires email OTP before the dashboard opens.
- [ ] Test Forgot Password using the verified email OTP.
- [ ] Test Change Password from the dashboard.
- [ ] Open Attendance History and confirm new records appear.
- [ ] Sign out and sign in with another student account.

## Teacher

- [ ] Create a teacher from Admin → Teachers.
- [ ] Confirm an activated teacher appears in the login selector.
- [ ] Confirm an incorrect password is rejected.
- [ ] Start a session with a configured subject and class/section.
- [ ] Confirm the QR changes every 15 seconds.
- [ ] Scan a current QR with an authenticated test student.
- [ ] Confirm the live attendance list refreshes.
- [ ] Confirm a second scan in the same session is rejected as a duplicate.
- [ ] Stop the session and confirm its QR can no longer mark attendance.
- [ ] Start sessions for two different teachers and confirm they remain independent.
- [ ] Export teacher reports as CSV and PDF.
- [ ] Deactivate a teacher and confirm the teacher can no longer log in.

## Admin

- [ ] Create the first Admin using the local setup page or `python app.py --create-admin`.
- [ ] Sign in at `/login/admin` (not linked from the public homepage).
- [ ] Add a subject and a class/section.
- [ ] Add, edit, activate, and deactivate a teacher.
- [ ] Reset a teacher password and test the new password.
- [ ] Confirm the teacher list does not display stored password hashes.
- [ ] Search for students by name and roll number.
- [ ] Open an individual student's attendance history.
- [ ] Activate/deactivate a student account.
- [ ] Configure the college GPS point and radius.
- [ ] Filter college attendance reports and export CSV/PDF.

## GPS and browser permissions

- [ ] Set the college location while physically at the chosen reference point.
- [ ] Scan a current QR from within the configured radius with an accurate GPS reading.
- [ ] Test from outside the radius and confirm attendance is rejected.
- [ ] Deny location permission and confirm attendance is rejected.
- [ ] Disable device location services and test the unavailable-location message.
- [ ] Test an inaccurate GPS reading and confirm it is rejected.
- [ ] Test on a mobile browser using HTTPS when accessing from another device.

## Security and persistence

- [ ] Try opening protected Student, Teacher, and Admin pages without signing in.
- [ ] Submit a POST form without its CSRF token and confirm it is rejected.
- [ ] Try an expired QR token and confirm it is rejected.
- [ ] Try an invalid QR token and confirm it is rejected.
- [ ] Confirm the same student cannot be counted twice in one session.
- [ ] Restart the application and confirm account and attendance records remain in SQLite.
- [ ] Back up `database/attendance.db` and verify that restoring the backup restores the records.

## Notes

- Email checks require valid SMTP settings in `.env`.
- Camera and location access require browser permission; non-local deployment requires HTTPS.
- Browser GPS can be spoofed on some devices. These tests do not prove that geofencing is tamper-proof.
- Face Recognition is intentionally not included in the current implementation.

## Setup and VS Code import verification

- [ ] Run `INSTALL_AND_RUN.bat` from the extracted project folder and confirm it creates `.venv` and installs `requirements.txt`.
- [ ] Confirm `verify_environment.py` reports all Flask, QR, and ReportLab imports as available.
- [ ] In VS Code, select `.venv\Scripts\python.exe` using **Python: Select Interpreter**.
- [ ] Reload the VS Code window and confirm there is no direct `dotenv` or `reportlab.lib.*` import in `app.py`.
- [ ] Confirm `verify_environment.py` reports all runtime dependencies, including ReportLab, as available.
- [ ] Deactivate a teacher while that teacher is already signed in; confirm protected teacher pages and session-start requests are rejected.
- [ ] Deactivate a student while that student is signed in; confirm protected student pages and attendance-mark requests are rejected.
