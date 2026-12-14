import sqlite3
from flask import (
    Flask,
    render_template,
    request,
    url_for,
    flash,
    redirect,
    session,
    make_response,
)
from werkzeug.exceptions import abort
import re
import bcrypt

import string
import random
import secrets

from fpdf import FPDF
from fpdf.fonts import FontFace
from fpdf.enums import TableCellFillMode

from datetime import datetime
from functools import wraps

from flask_mail import Mail, Message
from werkzeug.middleware.proxy_fix import ProxyFix

import os
from flask import send_from_directory

titleHeader = os.getenv("PROGRAM_TITLE", "Prairie Pointe")

# Base folder where this app lives
BASE_DIR = os.path.abspath(os.path.dirname(__file__))

# Path selection logic:
# 1) environment variable FACILITY_DB_PATH (recommended for test & prod)
# 2) fallback to local facilityDB.db next to app.py
DEFAULT_DB_PATH = os.path.join(BASE_DIR, "facilityDB.db")

def getDBConnection():
    db_path = os.getenv("FACILITY_DB_PATH", DEFAULT_DB_PATH)

    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    conn.execute("CREATE TABLE IF NOT EXISTS facilityDBCategories (id INTEGER PRIMARY KEY, category TEXT NOT NULL, sortOrder INTEGER NOT NULL DEFAULT 0)")
    conn.execute("CREATE TABLE IF NOT EXISTS facilityDBInventory (id INTEGER PRIMARY KEY, category TEXT NOT NULL, item TEXT NOT NULL, goal INTEGER NOT NULL DEFAULT 0, have INTEGER NOT NULL DEFAULT 0, enteredBy TEXT NOT NULL DEFAULT '', updatedAt TEXT NOT NULL DEFAULT '', sortOrder INTEGER NOT NULL DEFAULT 0)")
    conn.execute("CREATE TABLE IF NOT EXISTS facilityDBUsers (id INTEGER PRIMARY KEY, firstName TEXT NOT NULL DEFAULT '', lastName TEXT NOT NULL DEFAULT '', eMail TEXT NOT NULL, userName TEXT NOT NULL UNIQUE, permissions TEXT NOT NULL, passWord TEXT NOT NULL, resetStatus INTEGER NOT NULL DEFAULT 1, resetCode TEXT NOT NULL DEFAULT '', active INTEGER NOT NULL DEFAULT 1)")
    # Keep existing MVP databases usable while adding the audit and ordering
    # fields required by the current inventory workflow.
    for table, columns in {
        "facilityDBInventory": {
            "enteredBy": "TEXT NOT NULL DEFAULT ''",
            "updatedAt": "TEXT NOT NULL DEFAULT ''",
            "sortOrder": "INTEGER NOT NULL DEFAULT 0",
        },
        "facilityDBCategories": {
            "sortOrder": "INTEGER NOT NULL DEFAULT 0",
        },
        "facilityDBUsers": {
            "active": "INTEGER NOT NULL DEFAULT 1",
        },
    }.items():
        existing = {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}
        if existing:
            for name, definition in columns.items():
                if name not in existing:
                    conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {definition}")
    conn.commit()
    return conn


def getItemID(itemID):
    conn = getDBConnection()
    item = conn.execute(
        "SELECT * FROM facilityDBInventory WHERE id = ?", (itemID,)
    ).fetchone()
    conn.close()
    if item is None:
        abort(404)
    return item


def getUserID(userID):
    conn = getDBConnection()
    user = conn.execute(
        "SELECT * FROM facilityDBUSERS WHERE id = ?", (userID,)
    ).fetchone()
    conn.close()
    if user is None:
        abort(404)
    return user


def parse_quantity(value):
    try:
        quantity = int(value)
        return quantity if quantity >= 0 else None
    except (TypeError, ValueError):
        return None


def sendEmail(
    eMailAddress,
    eMailSender,
    eMailTextSource,
    eMailSubjectLine,
    userName,
    resetCode,
):
    msg = Message(
        eMailSubjectLine, sender=eMailSender, recipients=[eMailAddress]
    )
    msg.html = render_template(
        eMailTextSource, argumentsToRender=[userName, resetCode]
    )
    mail.send(msg)


class validatePassword:

    def __init__(self, passWord):
        self.passWord = passWord

    def testPasswordLength(self):
        testLength = len(self.passWord)
        if testLength < 8:
            return True
        else:
            return False

    def testPasswordUpperCase(self):
        testUpper = re.match(r"^(?=.*[A-Z]).*$", self.passWord)
        if not testUpper:
            return True
        else:
            return False

    def testPasswordNumeric(self):
        testNumeric = re.match(r"^(?=.*[0-9]).*$", self.passWord)
        if not testNumeric:
            return True
        else:
            return False

    def testPasswordSpecial(self):
        testSpecial = re.match(r"^(?=.*[-+_!@#$%^&*.,?]).*$", self.passWord)
        if not testSpecial:
            return True
        else:
            return False


# new instance to work with headers and footers
class PDF(FPDF):
    def header(self):
        # Rendering logo:
        # self.image("../docs/fpdf2-logo.png", 10, 8, 33)
        # Setting font: helvetica bold 15
        self.set_font("helvetica", style="B", size=15)
        # Printing title:
        self.cell(0, 5, titleHeader, border=False, align="C", ln=True)

    def footer(self):
        # Position cursor at 1.5 cm from bottom:
        self.set_y(-15)
        # Setting font: helvetica italic 8
        self.set_font("helvetica", style="I", size=8)
        # Printing time stamp
        self.cell(
            0,
            10,
            "Printed " + datetime.now().strftime("%m/%d/%Y"),
            border=False,
            align="C",
            ln=True,
        )
        # Printing page number:
        self.cell(0, 0, f"Page {self.page_no()} of {{nb}}", align="C")


# main app -- decorators for routes
app = Flask(__name__)
app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)

# Namecheap Private Email: SMTP submission uses SSL on port 465.
app.config["MAIL_SERVER"] = os.getenv("MAIL_SERVER", "mail.privateemail.com")
app.config["MAIL_PORT"] = int(os.getenv("MAIL_PORT", "465"))
app.config["MAIL_USERNAME"] = os.getenv("MAIL_USERNAME", "support@crowswood.com")
app.config["MAIL_PASSWORD"] = os.getenv("MAIL_PASSWORD", "")
app.config["MAIL_DEFAULT_SENDER"] = os.getenv("MAIL_DEFAULT_SENDER", app.config["MAIL_USERNAME"])
app.config["SUPPORT_EMAIL"] = os.getenv("SUPPORT_EMAIL", "support@crowswood.com")
app.config["PROGRAM_TITLE"] = titleHeader
app.config["MAIL_USE_TLS"] = False
app.config["MAIL_USE_SSL"] = True

mail = Mail(app)

app.config["SECRET_KEY"] = os.getenv("SECRET_KEY") or secrets.token_hex(32)
app.config["SESSION_COOKIE_HTTPONLY"] = True
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
app.config["SESSION_COOKIE_SECURE"] = os.getenv("SESSION_COOKIE_SECURE", "0") == "1"


def require_roles(*roles):
    """Protect administrative views using the permission stored at login."""
    def decorate(view):
        @wraps(view)
        def wrapped(*args, **kwargs):
            if not session.get("logged_in"):
                flash("Please log in to continue.", "warning")
                return redirect(url_for("loginUser"))
            conn = getDBConnection()
            account = conn.execute(
                "SELECT permissions, active FROM facilityDBUsers WHERE userName = ?",
                (session.get("user_name", ""),),
            ).fetchone()
            conn.close()
            if account is None or not account["active"]:
                session.clear()
                flash("Your account is inactive. Contact your site administrator.", "warning")
                return redirect(url_for("loginUser"))
            session["permissions"] = account["permissions"]
            if session.get("permissions") not in roles:
                abort(403)
            return view(*args, **kwargs)
        return wrapped
    return decorate


def inventory_editor(view):
    return require_roles("I", "A", "S")(view)


def site_admin(view):
    return require_roles("A", "S")(view)


@app.route("/favicon.ico")
def favicon():
    return send_from_directory(
        os.path.join(app.root_path, "static"), "favicon.ico"
    )


@app.route("/")
def index():
    return render_template("index.html", session=session, program_title=titleHeader,
                           landing_content=os.getenv("LANDING_CONTENT", ""))


@app.route("/shoppinglist")
def shoppingList():
    conn = getDBConnection()
    facilityDBInventory = conn.execute(
        "SELECT * FROM facilityDBInventory ORDER BY sortOrder, id"
    ).fetchall()
    facilityDBCategory = conn.execute(
        "SELECT * FROM facilityDBCategories ORDER BY sortOrder, id"
    ).fetchall()
    conn.close()
    return render_template(
        "shoppingList.html",
        facilityDBInventory=facilityDBInventory,
        facilityDBCategory=facilityDBCategory,
    )


# Admin tools


@app.route("/manageInventory")
@inventory_editor
def manageInventory():
    conn = getDBConnection()
    facilityDBInventory = conn.execute(
        "SELECT * FROM facilityDBInventory ORDER BY sortOrder, id"
    ).fetchall()
    facilityDBCategory = conn.execute(
        "SELECT * FROM facilityDBCategories ORDER BY sortOrder, id"
    ).fetchall()
    conn.close()
    return render_template(
        "inventoryManagement.html",
        facilityDBInventory=facilityDBInventory,
        facilityDBCategory=facilityDBCategory,
    )


@app.route("/userAdmin")
@site_admin
def userAdmin():
    conn = getDBConnection()
    facilityDBUsers = conn.execute("SELECT * FROM facilityDBUsers").fetchall()
    conn.close()
    return render_template("userAdmin.html", facilityDBUsers=facilityDBUsers)


# Add Item
@app.route("/addItem", methods=("GET", "POST"))
@inventory_editor
def addItem():
    if request.method == "POST":
        newCategory = request.form.get("category", "").strip()
        newItem = request.form.get("item", "").strip()
        newHave = parse_quantity(request.form.get("have"))
        newNeed = parse_quantity(request.form.get("goal"))
        conn = getDBConnection()
        category_exists = conn.execute(
            "SELECT 1 FROM facilityDBCategories WHERE category = ?", (newCategory,)
        ).fetchone()
        if not newCategory or not category_exists or not newItem or newHave is None or newNeed is None:
            conn.close()
            flash("Choose a category, enter an item name, and use non-negative whole numbers for quantities.", "warning")
            return redirect(url_for("addItem"))
        conn.execute(
            "INSERT INTO facilityDBInventory "
            "(category, item, have, goal, enteredBy, updatedAt) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (newCategory, newItem, newHave, newNeed,
             session.get("user_display", session.get("user_name", "")), datetime.now().strftime("%Y-%m-%d %H:%M:%S")),
        )
        conn.commit()
        conn.close()
        return redirect(url_for("manageInventory"))
    else:
        conn = getDBConnection()
        facilityDBCategory = conn.execute(
            "SELECT * FROM facilityDBCategories"
        ).fetchall()
        conn.close()
        return render_template(
            "addItem.html", facilityDBCategory=facilityDBCategory
        )


# Add New Category
@app.route("/addCategory", methods=("GET", "POST"))
@inventory_editor
def addCategory():
    if request.method == "POST":
        newCategory = request.form.get("category", "").strip()
        conn = getDBConnection()
        if not newCategory:
            conn.close()
            flash("Enter a category name.", "warning")
            return redirect(url_for("addCategory"))
        if conn.execute("SELECT 1 FROM facilityDBCategories WHERE category = ?", (newCategory,)).fetchone():
            conn.close()
            flash("That category already exists.", "warning")
            return redirect(url_for("addCategory"))
        conn.execute(
            "INSERT INTO facilityDBCategories (category) VALUES (?)",
            (newCategory,),
        )
        conn.commit()
        conn.close()
        return redirect(url_for("addItem"))

    elif request.method == "GET":
        conn = getDBConnection()
        facilityDBCategory = conn.execute(
            "SELECT * FROM facilityDBCategories"
        ).fetchall()
        conn.close()
        return render_template(
            "addCategory.html", facilityDBCategory=facilityDBCategory
        )


@app.route("/listCategories")
@inventory_editor
def listCategories():
    conn = getDBConnection()
    facilityDBCategory = conn.execute(
        "SELECT * FROM facilityDBCategories"
    ).fetchall()
    conn.close()
    return render_template(
        "listCategories.html", facilityDBCategory=facilityDBCategory
    )


@app.route("/<int:id>/editCategory", methods=("POST",))
@inventory_editor
def editCategory(id):
    new_name = request.form.get("category", "").strip()
    if not new_name:
        flash("Category name cannot be empty.", "warning")
        return redirect(url_for("listCategories"))
    conn = getDBConnection()
    current = conn.execute("SELECT category FROM facilityDBCategories WHERE id = ?", (id,)).fetchone()
    if current is None:
        conn.close()
        abort(404)
    duplicate = conn.execute(
        "SELECT 1 FROM facilityDBCategories WHERE category = ? AND id != ?",
        (new_name, id),
    ).fetchone()
    if duplicate:
        conn.close()
        flash("That category name already exists.", "warning")
        return redirect(url_for("listCategories"))
    conn.execute("UPDATE facilityDBCategories SET category = ? WHERE id = ?", (new_name, id))
    conn.execute("UPDATE facilityDBInventory SET category = ? WHERE category = ?", (new_name, current["category"]))
    conn.commit()
    conn.close()
    flash("Category and its items were updated.", "success")
    return redirect(url_for("listCategories"))


@app.route("/<kind>/<int:id>/move/<direction>", methods=("POST",))
@inventory_editor
def movePriority(kind, id, direction):
    if kind not in {"item", "category"} or direction not in {"up", "down"}:
        abort(404)
    table, key = ("facilityDBInventory", "category") if kind == "item" else ("facilityDBCategories", None)
    conn = getDBConnection()
    current = conn.execute(f"SELECT id, sortOrder{', category' if key else ''} FROM {table} WHERE id = ?", (id,)).fetchone()
    if current is None:
        conn.close()
        abort(404)
    if key:
        neighbors = conn.execute(
            "SELECT id FROM facilityDBInventory WHERE category = ? ORDER BY sortOrder, id",
            (current["category"],),
        ).fetchall()
    else:
        neighbors = conn.execute("SELECT id FROM facilityDBCategories ORDER BY sortOrder, id").fetchall()
    ordered = [row["id"] for row in neighbors]
    position = ordered.index(id)
    target = position - 1 if direction == "up" else position + 1
    if 0 <= target < len(ordered):
        ordered[position], ordered[target] = ordered[target], ordered[position]
        for order, row in enumerate(ordered):
            conn.execute(f"UPDATE {table} SET sortOrder = ? WHERE id = ?", (order, row))
        conn.commit()
    conn.close()
    return redirect(url_for("manageInventory"))


@app.route("/deleteEmptyCategory", methods=("GET", "POST"))
@inventory_editor
def deleteEmptyCategory():
    if request.method == "POST":
        toDelete = request.form.getlist("cbox[]")
        conn = getDBConnection()
        for category in toDelete:
            conn.execute(
                "DELETE FROM facilityDBCategories WHERE category = ? AND "
                "NOT EXISTS (SELECT 1 FROM facilityDBInventory WHERE category = ?)",
                (category, category),
            )
        conn.commit()
        emptyCategoryList = conn.execute(
            "SELECT id, category FROM facilityDBCategories c WHERE NOT EXISTS "
            "(SELECT 1 FROM facilityDBInventory i WHERE i.category = c.category) "
            "ORDER BY sortOrder, id"
        ).fetchall()
        conn.close()

        flash('"{}" successfully deleted!'.format(toDelete), "info")

        return render_template(
            "deleteEmptyCategory.html", emptyCategoryList=emptyCategoryList
        )
    else:
        conn = getDBConnection()
        emptyCategoryList = conn.execute(
            "SELECT id, category FROM facilityDBCategories c WHERE NOT EXISTS "
            "(SELECT 1 FROM facilityDBInventory i WHERE i.category = c.category) "
            "ORDER BY sortOrder, id"
        ).fetchall()
        conn.close()

        return render_template(
            "deleteEmptyCategory.html", emptyCategoryList=emptyCategoryList
        )


@app.route("/inventory")
@inventory_editor
def inventory():
    conn = getDBConnection()
    facilityDBInventory = conn.execute(
        "SELECT * FROM facilityDBInventory"
    ).fetchall()
    conn.close()
    return render_template(
        "inventory.html", facilityDBInventory=facilityDBInventory
    )


@app.route("/<int:id>/deleteItem", methods=("POST",))
@inventory_editor
def deleteItem(id):
    itemID = getItemID(id)
    conn = getDBConnection()
    conn.execute("DELETE FROM facilityDBInventory WHERE id=? ", (id,))
    conn.commit()
    conn.close()
    flash('"{}" successfully deleted!'.format(itemID["item"]), "info")
    return redirect(url_for("manageInventory"))


@app.route("/<int:id>/deleteUser", methods=("POST",))
@site_admin
def deleteUser(id):
    userID = getUserID(id)
    if userID["permissions"] == "S" and session.get("permissions") != "S":
        abort(403)
    conn = getDBConnection()
    conn.execute("DELETE FROM facilityDBUsers WHERE id=? ", (id,))
    conn.commit()
    conn.close()
    flash('"{}" successfully deleted!'.format(userID["userName"]), "info")
    return redirect(url_for("userAdmin"))


@app.route("/<int:id>/editItem", methods=("GET", "POST"))
@inventory_editor
def editItem(id):
    item = getItemID(id)
    conn = getDBConnection()
    facilityDBCategory = conn.execute(
        "SELECT * FROM facilityDBCategories"
    ).fetchall()
    conn.close()
    if request.method == "POST":
        item = request.form.get("item", "").strip()
        category = request.form.get("category", "").strip()
        have = parse_quantity(request.form.get("have"))
        goal = parse_quantity(request.form.get("goal"))
        if not item or have is None or goal is None:
            flash("Enter an item name and non-negative whole numbers for quantities.", "warning")
            return redirect(url_for("editItem", id=id))
        conn = getDBConnection()
        category_exists = conn.execute(
            "SELECT 1 FROM facilityDBCategories WHERE category = ?", (category,)
        ).fetchone()
        conn.close()
        if not category_exists:
            flash("Choose an existing category.", "warning")
            return redirect(url_for("editItem", id=id))
        conn = getDBConnection()
        conn.execute(
            "UPDATE facilityDBInventory SET item = ?, category = ?, "
            "have = ?, goal = ?, enteredBy = ?, updatedAt = ? WHERE id = ?",
            (item, category, have, goal, session.get("user_display", session.get("user_name", "")),
             datetime.now().strftime("%Y-%m-%d %H:%M:%S"), id),
        )
        conn.commit()
        conn.close()
        return redirect(url_for("manageInventory"))
    else:
        return render_template(
            "editItem.html", item=item, facilityDBCategory=facilityDBCategory
        )


@app.route("/<int:id>/editUser", methods=("GET", "POST"))
@site_admin
def editUser(id):
    user = getUserID(id)
    if user["permissions"] == "S" and session.get("permissions") != "S":
        abort(403)
    # conn = getDBConnection()
    # facilityDBUser = conn.execute('SELECT * FROM facilityDBUsers').fetchall()
    # conn.close()
    if request.method == "POST":
        lastName = request.form["lastName"]
        firstName = request.form["firstName"]
        eMail = request.form["eMail"]
        userName = eMail.strip()
        permissions = request.form.get("permissions", user["permissions"])
        active = 1 if request.form.get("active") == "1" else 0
        allowed_permissions = {"N", "I", "A"}
        if user["permissions"] == "S" and session.get("permissions") == "S":
            allowed_permissions.add("S")
        if permissions not in allowed_permissions or not eMail.strip() or not firstName.strip():
            flash("Enter a first name, email address, and valid permission level.", "warning")
            return redirect(url_for("editUser", id=id))
        conn = getDBConnection()
        duplicate_email = conn.execute(
            "SELECT 1 FROM facilityDBUsers WHERE eMail = ? AND id != ?", (eMail.strip(), id)
        ).fetchone()
        if duplicate_email:
            conn.close()
            flash("That email address is already assigned to another user.", "warning")
            return redirect(url_for("editUser", id=id))
        conn.execute(
            "UPDATE facilityDBUsers SET lastName = ?, firstName = ?, "
            "eMail = ?, userName = ?, permissions = ?, active = ? WHERE id = ?",
            (lastName, firstName, eMail, userName, permissions, active, id),
        )
        conn.commit()
        conn.close()
        return redirect(url_for("userAdmin"))
    return render_template("editUser.html", user=user)


@app.route("/loginUser")
def loginUser():
    return render_template("loginUser.html")


@app.route("/authenticateUser", methods=("POST",))
def authenticateUser():
    if request.method == "POST":
        uName = request.form.get("username", "").strip()
        pWord = request.form.get("password", "")
        pWord = pWord.encode("utf-8")

        conn = getDBConnection()
        facilityDBUsers = conn.execute(
            "SELECT * FROM facilityDBUsers WHERE userName = ?", (uName,)
        )
        userDBRows = facilityDBUsers.fetchone()
        # conn = getDBConnection()
        conn.close()

        if userDBRows is not None:
            permissions = userDBRows[5]
            pWordCheck = userDBRows[6]
            pWordTest = bool(userDBRows["active"]) and not userDBRows["resetStatus"] and bcrypt.checkpw(pWord, pWordCheck.encode("utf-8"))
        else:
            pWordTest = False

        if not pWordTest:
            flash("Login failed. Check your user name and password and try again.", "warning")
            return redirect(url_for("loginUser"))

        session["logged_in"] = True
        session["permissions"] = userDBRows["permissions"]
        session["user_name"] = uName
        session["user_display"] = ((userDBRows["firstName"] or "") + " " + (userDBRows["lastName"] or "")).strip()
        flash(
            "You are logged in. Use the extended menu to see your options.",
            "info",
        )
        return render_template("index.html")


@app.route("/logoutUser")
def logoutUser():
    session.clear()
    return redirect(url_for("index"))


@app.route("/registerUser", methods=("GET", "POST"))
@site_admin
def registerUser():
    if request.method == "POST":
        firstName = request.form["firstName"]
        lastName = request.form["lastName"]
        eMail = request.form["eMail"]
        userName = eMail.strip()
        permissions = request.form["permissions"]
        # passWord = request.form['passWord']

        # update values for entry to return
        contentDictionary = {
            "attribute": "value",
            "attributeValueFirstName": firstName,
            "attributeValueLastName": lastName,
            "attributeValueEmailAddress": eMail,
            "attributeValueUserName": userName,
            "attributeValuePermissions": permissions,
            # 'attributeValuePassWord': passWord
        }

        # converting password to array of bytes
        # passWordHash = passWord.encode('utf-8')

        # generating the salt
        # salt = bcrypt.gensalt()

        # Hashing the password
        # passWordHash = bcrypt.hashpw(passWordHash, salt)

        # convert it to a string for storage
        # passWordHash = str(passWordHash)
        # chop off first two characters
        # passWordHash = passWordHash[2:]

        # begin entry error tests

        entryErrors = False  # initialize

        # testPasswordTests = validatePassword(passWord)

        # test for length
        # if testPasswordTests.testPasswordLength():
        #    flash('Password must be at least 8 characters!', 'warning')
        #    entryErrors = True

        # test for upper case
        # if testPasswordTests.testPasswordUpperCase():
        #    flash('Password must have upper case character.', 'warning')
        #    entryErrors = True

        # test for digits
        # if testPasswordTests.testPasswordNumeric():
        #    flash('Password must have at least one number.','warning')
        #    entryErrors = True

        # test for special chars
        # if testPasswordTests.testPasswordSpecial():
        #    flash('Password must have special chars:
        #    - + _ ! @ # $ % ^ & * . , ?', 'warning')
        #    entryErrors = True

        conn = getDBConnection()
        account = conn.execute(
            "SELECT * FROM facilityDBUsers WHERE username = ?", (userName,)
        ).fetchone()

        # test if user name exists
        if account:
            flash(
                "This user name not available. Please chose another.",
                "warning",
            )
            entryErrors = True

        # test if email proper form
        if not re.match(r"[^@]+@[^@]+\.[^@]+", eMail):
            flash(
                "This is not a valid format for an email address!", "warning"
            )
            entryErrors = True

        if permissions not in {"I", "A"}:
            flash("Choose Inventory Manager or Site Admin.", "warning")
            entryErrors = True

        # test if required field not complete
        if not userName or not eMail:
            flash(
                "Please fill out the required fields on the form!", "warning"
            )
            entryErrors = True

        if entryErrors:
            conn.close()
            return render_template(
                "registerUser.html", contentDictionary=contentDictionary
            )

        else:
            # create a code
            randomLettersDigits = string.ascii_letters + string.digits
            resetCode = "".join(
                random.choice(randomLettersDigits) for _ in range(7)
            )
            # update database
            resetStatus = 1

            # Default bcrypt password hash
            default_password = (
                "$2a$12$2VGEB.3eVftC4UhHIOlZrOO0sDQJ9mpQ.olLVOqEbuW5lJYRZmBJ2"
            )
            conn.execute(
                "INSERT INTO facilityDBUsers "
                "(firstName, lastName, eMail, userName, permissions, passWord, resetStatus, resetCode, active) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1)",
                (
                    firstName,
                    lastName,
                    eMail,
                    userName,
                    permissions,
                    default_password,
                    resetStatus,
                    resetCode,
                ),
            )
            conn.commit()
            conn.close()

            # compose email

            eMailAddress = eMail
            eMailSender = app.config["MAIL_DEFAULT_SENDER"]
            eMailTextSource = "emailCreateText.html"
            eMailSubjectLine = "Responding to password creation request"

            sendEmail(
                eMailAddress,
                eMailSender,
                eMailTextSource,
                eMailSubjectLine,
                userName,
                resetCode,
            )
            #####

            flash(f"You have successfully registered {userName}", "success")
            return render_template(
                "registerUser.html", contentDictionary=contentDictionary
            )

    elif request.method == "GET":
        contentDictionary = {
            "attribute": "placeholder",
            "attributeValueFirstName": "First Name",
            "attributeValueLastName": "Last Name",
            "attributeValueEmailAddress": "Email Address",
            "attributeValueUserName": "User Name",
            "attributeValuePermissions": "Permissions",
            # 'attributeValuePassWord': 'Password'
        }
        return render_template(
            "registerUser.html", contentDictionary=contentDictionary
        )


@app.route("/checkUsers")
@site_admin
def checkUsers():
    conn = getDBConnection()
    facilityDBUsers = conn.execute("SELECT * FROM facilityDBUsers").fetchall()
    conn.close()
    return render_template("checkUsers.html", facilityDBUsers=facilityDBUsers)


# new user set password from email
@app.route("/newUserPassword")
def newUserPassword():
    code = request.args.get("code", "")
    conn = getDBConnection()
    user = conn.execute(
        "SELECT firstName, lastName, eMail, userName, permissions FROM facilityDBUsers WHERE resetCode = ? AND resetStatus = 1",
        (code,),
    ).fetchone() if code else None
    conn.close()
    return render_template("newUserPassword.html", user=user, code=code)


# user requests reset
@app.route("/resetRequest")
def resetRequest():
    return render_template("resetRequest.html")


# response to request

# First page triggered by email


@app.route("/newPasswordResponse")
def newPasswordResponse():
    return render_template("resetPasswordResponse.html")


@app.route("/resetPasswordResponse", methods=("GET", "POST"))
def resetPasswordResponse():
    if request.method == "POST":
        eMail = request.form["eMail"]
        userName = request.form["userName"]

        # search db for username
        conn = getDBConnection()

        emailExists = conn.execute(
            "SELECT eMail FROM facilityDBUsers "
            "WHERE eMail = ? AND userName = ?",
            (eMail, userName),
        ).fetchone()
        conn.close()
        if emailExists is not None:
            flash(
                "Email found. Recovery instructions sent.",
                "success",
            )
            randomLettersDigits = string.ascii_letters + string.digits
            resetCode = "".join(
                random.choice(randomLettersDigits) for _ in range(7)
            )
            # update database
            resetStatus = 1
            conn = getDBConnection()
            conn.execute(
                "UPDATE facilityDBUsers SET resetStatus = ?, "
                "resetCode = ? WHERE eMail = ?",
                (resetStatus, resetCode, eMail),
            )
            conn.commit()
            conn.close()

            eMailAddress = eMail
            eMailSender = app.config["MAIL_DEFAULT_SENDER"]
            eMailTextSource = "emailResetText.html"
            eMailSubjectLine = "Responding to password reset request"

            sendEmail(
                eMailAddress,
                eMailSender,
                eMailTextSource,
                eMailSubjectLine,
                userName,
                resetCode,
            )

            return render_template("resetPasswordResponse.html")
        else:
            flash(
                "Email not found. Try again or contact admin.",
                "warning",
            )
            return render_template("resetRequest.html")
    else:
        return render_template("resetPasswordResponse.html")


@app.route("/resetValidate", methods=("GET", "POST"))
def resetValidate():
    if request.method == "POST":
        resetCode = request.form["resetCode"]
        newPassWord = request.form["newPassWord"]

        entryErrors = False  # initialize

        testNewPasswordTests = validatePassword(newPassWord)

        # test for length
        if testNewPasswordTests.testPasswordLength():
            flash("Password must be at least 8 characters!", "warning")
            entryErrors = True

        # test for upper case
        if testNewPasswordTests.testPasswordUpperCase():
            flash(
                "Password must have at least one upper case character.",
                "warning",
            )
            entryErrors = True

        # test for digits
        if testNewPasswordTests.testPasswordNumeric():
            flash("Password must have at least one number.", "warning")
            entryErrors = True

        # test for special chars
        if testNewPasswordTests.testPasswordSpecial():
            flash(
                "Password must have a special character.",
                "warning",
            )
            entryErrors = True

        # return render_template('resetPasswordResponse.html')
        if entryErrors:
            flash("Enter a valid password using all the listed requirements.", "warning")
            if request.form.get("firstName") is not None:
                return redirect(url_for("newUserPassword", code=resetCode))
            return redirect(url_for("newPasswordResponse"))

        else:
            # hit database for resetCode validity
            conn = getDBConnection()
            resetCodeDB = conn.execute(
                "SELECT id FROM facilityDBUsers WHERE resetCode = ? AND resetStatus = 1",
                (resetCode,),
            ).fetchone()
            conn.close()
            if resetCodeDB is not None:
                email = request.form.get("eMail", "").strip()
                first_name = request.form.get("firstName", "").strip()
                last_name = request.form.get("lastName", "").strip()
                if request.form.get("firstName") is not None and (
                    not email or not first_name or not re.match(r"[^@]+@[^@]+\.[^@]+", email)
                ):
                    flash("Enter a first name and valid email address.", "warning")
                    return redirect(url_for("newUserPassword", code=resetCode))
                # hash the password
                # converting password to array of bytes
                newPassWord = newPassWord.encode("utf-8")
                # generating the salt
                salt = bcrypt.gensalt()
                # Hashing the password
                newPassWord = bcrypt.hashpw(newPassWord, salt)
                # convert it to a string for storage
                newPassWord = newPassWord.decode("utf-8")

                # update the resetStatus to 0
                # update the resetCode to none
                conn = getDBConnection()
                update_query = (
                    "UPDATE facilityDBUsers SET passWord = ?, "
                    "resetStatus = ?, resetCode = ? WHERE resetCode = ?"
                )
                conn.execute(
                    update_query,
                    (newPassWord, "0", "none", resetCode),
                )
                # Invitation forms may include editable profile details. The
                # permission remains controlled by the administrator.
                if request.form.get("firstName") is not None:
                    conn.execute(
                        "UPDATE facilityDBUsers SET firstName = ?, lastName = ?, eMail = ?, userName = ? WHERE id = ?",
                        (first_name, last_name, email, email, resetCodeDB["id"]),
                    )
                conn.commit()
                conn.close()
                flash("Welcome! Your password is set. You can now log in." if request.form.get("firstName") is not None else "Password updated. You can now log in.", "success")
                return redirect(url_for("loginUser"))
            else:
                flash(
                    "Your reset request failed. Please be sure you are using "
                    "the right reset code.",
                    "danger",
                )
                return render_template("resetPasswordResponse.html")


@app.route("/pdfList")
def pdfList():
    # Run the inventory query
    conn = getDBConnection()
    facilityDBInventory = conn.execute(
        "SELECT i.category, i.item, i.goal, i.have FROM facilityDBInventory i "
        "LEFT JOIN facilityDBCategories c ON c.category = i.category "
        "ORDER BY c.sortOrder, i.sortOrder, i.id"
    ).fetchall()
    conn.close()

    # start with header row for FPDF2 table maker
    resultList = [["category", "item", "needed"]]

    # calculate needed
    calculatedList = []
    for rowInventory in facilityDBInventory:
        numberNeeded = rowInventory[2] - rowInventory[3]
        if numberNeeded < 0:
            numberNeeded = 0
        if numberNeeded > 0:
            newInventoryRow = [rowInventory[0], rowInventory[1], numberNeeded]
            calculatedList.append(newInventoryRow)

    # use list comprehension for converting all elements to strings
    # then append to result list
    for rowEntry in calculatedList:
        newEntryRow = [str(x) for x in rowEntry]
        resultList.append(newEntryRow)

    # Instantiation of inherited class
    pdf = PDF()
    pdf.set_font("helvetica", size=10)

    # Basic table:
    pdf.add_page()

    pdf.set_draw_color(0, 0, 0)
    pdf.set_line_width(0.3)
    headings_style = FontFace(
        emphasis="BOLD", color=0, fill_color=(255, 255, 255)
    )

    pdf.cell(0, 10, "Shopping List - " + datetime.now().strftime("%m/%d/%Y"), border=False, align="C", ln=True)

    with pdf.table(
        borders_layout="NO_HORIZONTAL_LINES",
        cell_fill_color=(211, 211, 211),
        cell_fill_mode=TableCellFillMode.ROWS,
        col_widths=(42, 39, 35),
        headings_style=headings_style,
        line_height=6,
        text_align=("LEFT", "CENTER", "RIGHT"),
        width=160,
    ) as table:
        for data_row in resultList:
            row = table.row()
            for datum in data_row:
                row.cell(datum)

    response = make_response(bytes(pdf.output()))
    response.headers["Content-Type"] = "application/pdf"
    return response
