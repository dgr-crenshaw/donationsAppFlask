"""Create the first Super Admin in this instance's database."""

import getpass

import bcrypt

from app import getDBConnection, validatePassword


def valid_password(password):
    check = validatePassword(password)
    return not any((check.testPasswordLength(), check.testPasswordUpperCase(),
                    check.testPasswordNumeric(), check.testPasswordSpecial()))


def main():
    first_name = input("First name: ").strip()
    last_name = input("Last name: ").strip()
    email = input("Email address: ").strip()
    if not first_name or not email or "@" not in email:
        raise SystemExit("A first name and valid email address are required.")
    password = getpass.getpass("Password: ")
    if not valid_password(password):
        raise SystemExit("Password must have 8+ characters, uppercase, number, and an allowed special character.")

    conn = getDBConnection()
    existing = conn.execute("SELECT id FROM facilityDBUsers WHERE userName = ?", (email,)).fetchone()
    if existing:
        conn.close()
        raise SystemExit("An account with that email already exists.")
    password_hash = bcrypt.hashpw(password.encode("utf-8"), bcrypt.gensalt()).decode("utf-8")
    conn.execute(
        "INSERT INTO facilityDBUsers "
        "(firstName, lastName, eMail, userName, permissions, passWord, resetStatus, resetCode, active) "
        "VALUES (?, ?, ?, ?, 'S', ?, 0, 'none', 1)",
        (first_name, last_name, email, email, password_hash),
    )
    conn.commit()
    conn.close()
    print(f"Created Super Admin for {email}.")


if __name__ == "__main__":
    main()
