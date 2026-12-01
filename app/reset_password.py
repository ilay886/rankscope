"""Reset a RankScope account password (run reset-password.bat)."""
import getpass

from . import auth, db


def main() -> None:
    db.conn()
    users = db.query("SELECT id, email, name FROM users ORDER BY id")
    if not users:
        print("No accounts yet - open RankScope and create one.")
        return
    print("RankScope accounts:")
    for i, u in enumerate(users, 1):
        print(f"  {i}. {u['email']}" + (f"  ({u['name']})" if u["name"] else ""))
    pick = input("\nNumber of the account to reset [1]: ").strip() or "1"
    try:
        u = users[int(pick) - 1]
    except (ValueError, IndexError):
        print("Not a valid number.")
        return
    while True:
        pw = getpass.getpass("New password (min 8 characters, typing is hidden): ")
        if len(pw) < 8:
            print("Too short, try again.")
            continue
        if getpass.getpass("Type it again: ") != pw:
            print("They don't match, try again.")
            continue
        break
    db.execute("UPDATE users SET password_hash=? WHERE id=?", (auth.hash_password(pw), u["id"]))
    db.execute("DELETE FROM sessions WHERE user_id=?", (u["id"],))
    print(f"\nDone! Log in to RankScope as {u['email']} with your new password.")


if __name__ == "__main__":
    main()
