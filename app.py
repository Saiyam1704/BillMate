from flask import Flask, render_template, request, redirect, send_file, session
import sqlite3
from datetime import datetime
from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas
import os
import shutil
from functools import wraps

app = Flask(__name__)
app.secret_key = "billmate_secret_key_123"


# ---------------- LOGIN PROTECTION ----------------

def login_required(func):
    @wraps(func)
    def wrapper(*args, **kwargs):
        if "user_id" not in session:
            return redirect("/login")
        return func(*args, **kwargs)
    return wrapper


def current_user_id():
    return session.get("user_id")


# ---------------- DATABASE CONNECTION ----------------

def get_db_connection():
    return sqlite3.connect("billing.db")


# ---------------- BUSINESS PROFILE HELPER ----------------

def ensure_business_profile(cursor, user_id):
    cursor.execute(
        "SELECT COUNT(*) FROM business_profile WHERE user_id = ?",
        (user_id,)
    )
    count = cursor.fetchone()[0]

    if count == 0:
        cursor.execute("""
            INSERT INTO business_profile (
                user_id, shop_name, owner_name, phone, email,
                address, gstin, upi_id, bank_details
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            user_id,
            "My Store",
            "Owner Name",
            "9999999999",
            "business@example.com",
            "Business Address",
            "GSTIN123456789",
            "yourupi@upi",
            "Bank Name, Account No, IFSC"
        ))


# ---------------- LEDGER HELPER FUNCTIONS ----------------

def get_customer_balance(cursor, customer_id, user_id):
    cursor.execute("""
        SELECT balance 
        FROM customer_ledger
        WHERE customer_id = ? AND user_id = ?
        ORDER BY id DESC
        LIMIT 1
    """, (customer_id, user_id))

    result = cursor.fetchone()

    if result:
        return float(result[0])

    return 0


def add_ledger_entry(
    cursor,
    user_id,
    customer_id,
    invoice_id,
    entry_type,
    description,
    debit,
    credit,
    payment_method,
    note
):
    old_balance = get_customer_balance(cursor, customer_id, user_id)
    new_balance = old_balance + debit - credit
    entry_date = datetime.now().strftime("%d-%m-%Y %H:%M:%S")

    cursor.execute("""
        INSERT INTO customer_ledger (
            user_id, customer_id, invoice_id, entry_date, entry_type,
            description, debit, credit, balance,
            payment_method, note
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    """, (
        user_id, customer_id, invoice_id, entry_date, entry_type,
        description, debit, credit, new_balance,
        payment_method, note
    ))

    return cursor.lastrowid


# ---------------- DATABASE CREATION ----------------

def add_column_safely(cursor, table_name, column_name, column_type):
    try:
        cursor.execute(f"ALTER TABLE {table_name} ADD COLUMN {column_name} {column_type}")
    except sqlite3.OperationalError:
        pass


def init_db():
    conn = get_db_connection()
    cursor = conn.cursor()

    # Users table
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            full_name TEXT,
            username TEXT UNIQUE NOT NULL,
            email TEXT,
            password TEXT NOT NULL,
            created_at TEXT
        )
    """)

    add_column_safely(cursor, "users", "full_name", "TEXT")
    add_column_safely(cursor, "users", "email", "TEXT")
    add_column_safely(cursor, "users", "created_at", "TEXT")

    cursor.execute("SELECT COUNT(*) FROM users")
    user_count = cursor.fetchone()[0]

    if user_count == 0:
        cursor.execute("""
            INSERT INTO users (full_name, username, email, password, created_at)
            VALUES (?, ?, ?, ?, ?)
        """, (
            "Admin User",
            "admin",
            "admin@billmate.com",
            "admin123",
            datetime.now().strftime("%d-%m-%Y %H:%M:%S")
        ))

    # Business profile table
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS business_profile (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER DEFAULT 1,
            shop_name TEXT,
            owner_name TEXT,
            phone TEXT,
            email TEXT,
            address TEXT,
            gstin TEXT,
            upi_id TEXT,
            bank_details TEXT,
            FOREIGN KEY(user_id) REFERENCES users(id)
        )
    """)

    add_column_safely(cursor, "business_profile", "user_id", "INTEGER DEFAULT 1")

    # Customers table
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS customers (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER DEFAULT 1,
            name TEXT NOT NULL,
            phone TEXT NOT NULL,
            email TEXT,
            address TEXT,
            gstin TEXT,
            FOREIGN KEY(user_id) REFERENCES users(id)
        )
    """)

    add_column_safely(cursor, "customers", "user_id", "INTEGER DEFAULT 1")

    # Products table
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS products (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER DEFAULT 1,
            name TEXT NOT NULL,
            category TEXT,
            price REAL NOT NULL,
            gst_rate REAL NOT NULL,
            stock INTEGER NOT NULL,
            hsn_code TEXT,
            FOREIGN KEY(user_id) REFERENCES users(id)
        )
    """)

    add_column_safely(cursor, "products", "user_id", "INTEGER DEFAULT 1")

    # Invoices table
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS invoices (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER DEFAULT 1,
            invoice_number TEXT NOT NULL,
            customer_id INTEGER,
            invoice_date TEXT,
            subtotal REAL,
            gst_amount REAL,
            grand_total REAL,
            payment_status TEXT DEFAULT 'Unpaid',
            amount_paid REAL DEFAULT 0,
            balance_amount REAL DEFAULT 0,
            payment_method TEXT DEFAULT 'Cash',
            due_date TEXT,
            is_cancelled INTEGER DEFAULT 0,
            cancel_date TEXT,
            FOREIGN KEY(user_id) REFERENCES users(id),
            FOREIGN KEY(customer_id) REFERENCES customers(id)
        )
    """)

    invoice_columns = [
        ("user_id", "INTEGER DEFAULT 1"),
        ("payment_status", "TEXT DEFAULT 'Unpaid'"),
        ("amount_paid", "REAL DEFAULT 0"),
        ("balance_amount", "REAL DEFAULT 0"),
        ("payment_method", "TEXT DEFAULT 'Cash'"),
        ("due_date", "TEXT"),
        ("is_cancelled", "INTEGER DEFAULT 0"),
        ("cancel_date", "TEXT")
    ]

    for column_name, column_type in invoice_columns:
        add_column_safely(cursor, "invoices", column_name, column_type)

    # Invoice items table
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS invoice_items (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            invoice_id INTEGER,
            product_id INTEGER,
            quantity INTEGER,
            price REAL,
            gst_rate REAL,
            total REAL,
            FOREIGN KEY(invoice_id) REFERENCES invoices(id),
            FOREIGN KEY(product_id) REFERENCES products(id)
        )
    """)

    # Customer ledger table
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS customer_ledger (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER DEFAULT 1,
            customer_id INTEGER,
            invoice_id INTEGER,
            entry_date TEXT,
            entry_type TEXT,
            description TEXT,
            debit REAL DEFAULT 0,
            credit REAL DEFAULT 0,
            balance REAL DEFAULT 0,
            payment_method TEXT,
            note TEXT,
            FOREIGN KEY(user_id) REFERENCES users(id),
            FOREIGN KEY(customer_id) REFERENCES customers(id),
            FOREIGN KEY(invoice_id) REFERENCES invoices(id)
        )
    """)

    add_column_safely(cursor, "customer_ledger", "user_id", "INTEGER DEFAULT 1")

    # Attach old existing data to admin user
    cursor.execute("UPDATE business_profile SET user_id = 1 WHERE user_id IS NULL")
    cursor.execute("UPDATE customers SET user_id = 1 WHERE user_id IS NULL")
    cursor.execute("UPDATE products SET user_id = 1 WHERE user_id IS NULL")
    cursor.execute("UPDATE invoices SET user_id = 1 WHERE user_id IS NULL")
    cursor.execute("UPDATE customer_ledger SET user_id = 1 WHERE user_id IS NULL")

    ensure_business_profile(cursor, 1)

    conn.commit()
    conn.close()


# ---------------- AUTH ----------------

@app.route("/register", methods=["GET", "POST"])
def register():
    error = ""
    success = ""

    if request.method == "POST":
        full_name = request.form["full_name"].strip()
        username = request.form["username"].strip()
        email = request.form["email"].strip()
        password = request.form["password"]
        confirm_password = request.form["confirm_password"]

        if password != confirm_password:
            error = "Password and confirm password do not match!"
            return render_template("register.html", error=error, success=success)

        if len(password) < 6:
            error = "Password must be at least 6 characters long!"
            return render_template("register.html", error=error, success=success)

        conn = get_db_connection()
        cursor = conn.cursor()

        cursor.execute("SELECT id FROM users WHERE username = ?", (username,))
        existing_username = cursor.fetchone()

        if existing_username:
            conn.close()
            error = "Username already exists!"
            return render_template("register.html", error=error, success=success)

        cursor.execute("SELECT id FROM users WHERE email = ?", (email,))
        existing_email = cursor.fetchone()

        if existing_email:
            conn.close()
            error = "Email already registered!"
            return render_template("register.html", error=error, success=success)

        created_at = datetime.now().strftime("%d-%m-%Y %H:%M:%S")

        cursor.execute("""
            INSERT INTO users (full_name, username, email, password, created_at)
            VALUES (?, ?, ?, ?, ?)
        """, (full_name, username, email, password, created_at))

        new_user_id = cursor.lastrowid
        ensure_business_profile(cursor, new_user_id)

        conn.commit()
        conn.close()

        success = "Registration successful! You can now login."

    return render_template("register.html", error=error, success=success)


@app.route("/login", methods=["GET", "POST"])
def login():
    error = ""

    if request.method == "POST":
        username = request.form["username"].strip()
        password = request.form["password"]

        conn = get_db_connection()
        cursor = conn.cursor()

        cursor.execute("""
            SELECT id, username, full_name
            FROM users
            WHERE username = ? AND password = ?
        """, (username, password))

        user = cursor.fetchone()

        if user:
            ensure_business_profile(cursor, user[0])
            conn.commit()
            conn.close()

            session["user_id"] = user[0]
            session["username"] = user[1]
            session["full_name"] = user[2] if user[2] else user[1]

            return redirect("/")
        else:
            conn.close()
            error = "Invalid username or password!"

    return render_template("login.html", error=error)


@app.route("/logout")
def logout():
    session.clear()
    return redirect("/login")


# ---------------- DASHBOARD / HOME ----------------

@app.route("/")
@login_required
def home():
    user_id = current_user_id()

    conn = get_db_connection()
    cursor = conn.cursor()

    cursor.execute("SELECT COUNT(*) FROM customers WHERE user_id = ?", (user_id,))
    total_customers = cursor.fetchone()[0]

    cursor.execute("SELECT COUNT(*) FROM products WHERE user_id = ?", (user_id,))
    total_products = cursor.fetchone()[0]

    cursor.execute("SELECT COUNT(*) FROM invoices WHERE user_id = ? AND is_cancelled = 0", (user_id,))
    total_invoices = cursor.fetchone()[0]

    cursor.execute("SELECT COUNT(*) FROM invoices WHERE user_id = ? AND is_cancelled = 1", (user_id,))
    cancelled_invoices = cursor.fetchone()[0]

    cursor.execute("SELECT SUM(grand_total) FROM invoices WHERE user_id = ? AND is_cancelled = 0", (user_id,))
    total_sales = cursor.fetchone()[0] or 0

    cursor.execute("SELECT SUM(gst_amount) FROM invoices WHERE user_id = ? AND is_cancelled = 0", (user_id,))
    total_gst = cursor.fetchone()[0] or 0

    cursor.execute("SELECT SUM(amount_paid) FROM invoices WHERE user_id = ? AND is_cancelled = 0", (user_id,))
    total_amount_paid = cursor.fetchone()[0] or 0

    cursor.execute("SELECT SUM(balance_amount) FROM invoices WHERE user_id = ? AND is_cancelled = 0", (user_id,))
    total_balance_amount = cursor.fetchone()[0] or 0

    cursor.execute("SELECT COUNT(*) FROM products WHERE user_id = ? AND stock <= 5", (user_id,))
    low_stock = cursor.fetchone()[0]

    cursor.execute("""
        SELECT COUNT(*) FROM invoices
        WHERE user_id = ? AND payment_status = 'Paid' AND is_cancelled = 0
    """, (user_id,))
    paid_invoices = cursor.fetchone()[0]

    cursor.execute("""
        SELECT COUNT(*) FROM invoices
        WHERE user_id = ? AND payment_status = 'Unpaid' AND is_cancelled = 0
    """, (user_id,))
    unpaid_invoices = cursor.fetchone()[0]

    cursor.execute("""
        SELECT COUNT(*) FROM invoices
        WHERE user_id = ? AND payment_status = 'Partial' AND is_cancelled = 0
    """, (user_id,))
    partial_invoices = cursor.fetchone()[0]

    cursor.execute("""
        SELECT SUM(balance)
        FROM (
            SELECT customer_id, MAX(id) AS latest_id
            FROM customer_ledger
            WHERE user_id = ?
            GROUP BY customer_id
        ) latest
        JOIN customer_ledger ON customer_ledger.id = latest.latest_id
    """, (user_id,))
    total_ledger_balance = cursor.fetchone()[0] or 0

    conn.close()

    return render_template(
        "index.html",
        total_customers=total_customers,
        total_products=total_products,
        total_invoices=total_invoices,
        cancelled_invoices=cancelled_invoices,
        total_sales=total_sales,
        total_gst=total_gst,
        total_amount_paid=total_amount_paid,
        total_balance_amount=total_balance_amount,
        total_ledger_balance=total_ledger_balance,
        low_stock=low_stock,
        paid_invoices=paid_invoices,
        unpaid_invoices=unpaid_invoices,
        partial_invoices=partial_invoices
    )


# ---------------- BUSINESS PROFILE ----------------

@app.route("/business_profile")
@login_required
def business_profile():
    user_id = current_user_id()

    conn = get_db_connection()
    cursor = conn.cursor()

    ensure_business_profile(cursor, user_id)

    cursor.execute(
        "SELECT * FROM business_profile WHERE user_id = ? LIMIT 1",
        (user_id,)
    )
    profile = cursor.fetchone()

    conn.commit()
    conn.close()

    return render_template("business_profile.html", profile=profile)


@app.route("/update_business_profile", methods=["POST"])
@login_required
def update_business_profile():
    user_id = current_user_id()

    shop_name = request.form["shop_name"]
    owner_name = request.form["owner_name"]
    phone = request.form["phone"]
    email = request.form["email"]
    address = request.form["address"]
    gstin = request.form["gstin"]
    upi_id = request.form["upi_id"]
    bank_details = request.form["bank_details"]

    conn = get_db_connection()
    cursor = conn.cursor()

    ensure_business_profile(cursor, user_id)

    cursor.execute("""
        UPDATE business_profile
        SET shop_name = ?, owner_name = ?, phone = ?, email = ?,
            address = ?, gstin = ?, upi_id = ?, bank_details = ?
        WHERE user_id = ?
    """, (
        shop_name, owner_name, phone, email,
        address, gstin, upi_id, bank_details,
        user_id
    ))

    conn.commit()
    conn.close()

    return redirect("/business_profile")


# ---------------- CUSTOMERS ----------------

@app.route("/customers")
@login_required
def customers():
    user_id = current_user_id()
    search = request.args.get("search", "")

    conn = get_db_connection()
    cursor = conn.cursor()

    if search:
        cursor.execute("""
            SELECT * FROM customers
            WHERE user_id = ?
            AND (name LIKE ? OR phone LIKE ? OR email LIKE ? OR gstin LIKE ?)
        """, (
            user_id,
            f"%{search}%",
            f"%{search}%",
            f"%{search}%",
            f"%{search}%"
        ))
    else:
        cursor.execute(
            "SELECT * FROM customers WHERE user_id = ?",
            (user_id,)
        )

    customers = cursor.fetchall()
    conn.close()

    return render_template("customers.html", customers=customers, search=search)


@app.route("/add_customer", methods=["POST"])
@login_required
def add_customer():
    user_id = current_user_id()

    name = request.form["name"]
    phone = request.form["phone"]
    email = request.form["email"]
    address = request.form["address"]
    gstin = request.form["gstin"]

    conn = get_db_connection()
    cursor = conn.cursor()

    cursor.execute("""
        INSERT INTO customers (user_id, name, phone, email, address, gstin)
        VALUES (?, ?, ?, ?, ?, ?)
    """, (user_id, name, phone, email, address, gstin))

    conn.commit()
    conn.close()

    return redirect("/customers")


@app.route("/delete_customer/<int:customer_id>")
@login_required
def delete_customer(customer_id):
    user_id = current_user_id()

    conn = get_db_connection()
    cursor = conn.cursor()

    cursor.execute(
        "DELETE FROM customers WHERE id = ? AND user_id = ?",
        (customer_id, user_id)
    )

    conn.commit()
    conn.close()

    return redirect("/customers")


@app.route("/edit_customer/<int:customer_id>")
@login_required
def edit_customer(customer_id):
    user_id = current_user_id()

    conn = get_db_connection()
    cursor = conn.cursor()

    cursor.execute(
        "SELECT * FROM customers WHERE id = ? AND user_id = ?",
        (customer_id, user_id)
    )
    customer = cursor.fetchone()

    conn.close()

    if customer is None:
        return "Customer not found!"

    return render_template("edit_customer.html", customer=customer)


@app.route("/update_customer/<int:customer_id>", methods=["POST"])
@login_required
def update_customer(customer_id):
    user_id = current_user_id()

    name = request.form["name"]
    phone = request.form["phone"]
    email = request.form["email"]
    address = request.form["address"]
    gstin = request.form["gstin"]

    conn = get_db_connection()
    cursor = conn.cursor()

    cursor.execute("""
        UPDATE customers
        SET name = ?, phone = ?, email = ?, address = ?, gstin = ?
        WHERE id = ? AND user_id = ?
    """, (name, phone, email, address, gstin, customer_id, user_id))

    conn.commit()
    conn.close()

    return redirect("/customers")


# ---------------- CUSTOMER LEDGER ----------------

@app.route("/customer_ledger")
@login_required
def customer_ledger():
    user_id = current_user_id()

    conn = get_db_connection()
    cursor = conn.cursor()

    cursor.execute("""
        SELECT customers.id, customers.name, customers.phone, customers.email,
               COALESCE(latest.balance, 0) AS current_balance
        FROM customers
        LEFT JOIN (
            SELECT cl1.customer_id, cl1.balance
            FROM customer_ledger cl1
            INNER JOIN (
                SELECT customer_id, MAX(id) AS max_id
                FROM customer_ledger
                WHERE user_id = ?
                GROUP BY customer_id
            ) cl2 ON cl1.id = cl2.max_id
        ) latest ON customers.id = latest.customer_id
        WHERE customers.user_id = ?
        ORDER BY current_balance DESC
    """, (user_id, user_id))

    customers = cursor.fetchall()

    cursor.execute("""
        SELECT SUM(balance)
        FROM (
            SELECT customer_id, MAX(id) AS latest_id
            FROM customer_ledger
            WHERE user_id = ?
            GROUP BY customer_id
        ) latest
        JOIN customer_ledger ON customer_ledger.id = latest.latest_id
    """, (user_id,))

    total_pending = cursor.fetchone()[0] or 0

    conn.close()

    return render_template(
        "customer_ledger.html",
        customers=customers,
        total_pending=total_pending
    )


@app.route("/view_customer_ledger/<int:customer_id>")
@login_required
def view_customer_ledger(customer_id):
    user_id = current_user_id()

    conn = get_db_connection()
    cursor = conn.cursor()

    cursor.execute(
        "SELECT * FROM customers WHERE id = ? AND user_id = ?",
        (customer_id, user_id)
    )
    customer = cursor.fetchone()

    if customer is None:
        conn.close()
        return "Customer not found!"

    cursor.execute("""
        SELECT customer_ledger.id, customer_ledger.entry_date,
               customer_ledger.entry_type, customer_ledger.description,
               customer_ledger.debit, customer_ledger.credit,
               customer_ledger.balance, customer_ledger.payment_method,
               customer_ledger.note, invoices.invoice_number
        FROM customer_ledger
        LEFT JOIN invoices ON customer_ledger.invoice_id = invoices.id
        WHERE customer_ledger.customer_id = ?
        AND customer_ledger.user_id = ?
        ORDER BY customer_ledger.id DESC
    """, (customer_id, user_id))

    ledger_entries = cursor.fetchall()
    current_balance = get_customer_balance(cursor, customer_id, user_id)

    conn.close()

    return render_template(
        "view_customer_ledger.html",
        customer=customer,
        ledger_entries=ledger_entries,
        current_balance=current_balance
    )


@app.route("/receive_payment/<int:customer_id>")
@login_required
def receive_payment(customer_id):
    user_id = current_user_id()

    conn = get_db_connection()
    cursor = conn.cursor()

    cursor.execute(
        "SELECT * FROM customers WHERE id = ? AND user_id = ?",
        (customer_id, user_id)
    )
    customer = cursor.fetchone()

    if customer is None:
        conn.close()
        return "Customer not found!"

    current_balance = get_customer_balance(cursor, customer_id, user_id)

    conn.close()

    return render_template(
        "receive_payment.html",
        customer=customer,
        current_balance=current_balance
    )


@app.route("/save_customer_payment/<int:customer_id>", methods=["POST"])
@login_required
def save_customer_payment(customer_id):
    user_id = current_user_id()

    amount_received = float(request.form["amount_received"])
    payment_method = request.form["payment_method"]
    note = request.form.get("note", "")

    if amount_received <= 0:
        return "Payment amount must be greater than 0!"

    if payment_method not in ["Cash", "UPI", "Card", "Bank Transfer", "Other"]:
        return "Invalid payment method!"

    conn = get_db_connection()
    cursor = conn.cursor()

    cursor.execute(
        "SELECT * FROM customers WHERE id = ? AND user_id = ?",
        (customer_id, user_id)
    )
    customer = cursor.fetchone()

    if customer is None:
        conn.close()
        return "Customer not found!"

    current_balance = get_customer_balance(cursor, customer_id, user_id)

    if current_balance <= 0:
        conn.close()
        return "This customer has no pending balance!"

    if amount_received > current_balance:
        conn.close()
        return "Payment amount cannot be greater than customer pending balance!"

    ledger_id = add_ledger_entry(
        cursor=cursor,
        user_id=user_id,
        customer_id=customer_id,
        invoice_id=None,
        entry_type="Payment Received",
        description="Payment received from customer",
        debit=0,
        credit=amount_received,
        payment_method=payment_method,
        note=note
    )

    conn.commit()
    conn.close()

    return redirect(f"/download_payment_receipt/{ledger_id}")


@app.route("/download_payment_receipt/<int:ledger_id>")
@login_required
def download_payment_receipt(ledger_id):
    user_id = current_user_id()

    conn = get_db_connection()
    cursor = conn.cursor()

    cursor.execute(
        "SELECT * FROM business_profile WHERE user_id = ? LIMIT 1",
        (user_id,)
    )
    profile = cursor.fetchone()

    cursor.execute("""
        SELECT customer_ledger.id, customer_ledger.entry_date,
               customer_ledger.entry_type, customer_ledger.description,
               customer_ledger.debit, customer_ledger.credit,
               customer_ledger.balance, customer_ledger.payment_method,
               customer_ledger.note,
               customers.name, customers.phone, customers.email, customers.address
        FROM customer_ledger
        JOIN customers ON customer_ledger.customer_id = customers.id
        WHERE customer_ledger.id = ?
        AND customer_ledger.user_id = ?
    """, (ledger_id, user_id))

    receipt = cursor.fetchone()
    conn.close()

    if receipt is None:
        return "Receipt not found!"

    if not os.path.exists("receipts"):
        os.makedirs("receipts")

    receipt_path = f"receipts/payment_receipt_{user_id}_{ledger_id}.pdf"

    c = canvas.Canvas(receipt_path, pagesize=A4)
    width, height = A4

    y = height - 50

    c.setFont("Helvetica-Bold", 20)
    c.drawString(50, y, str(profile[2]))

    y -= 22
    c.setFont("Helvetica", 10)
    c.drawString(50, y, f"Phone: {profile[4]} | Email: {profile[5]}")
    y -= 16
    c.drawString(50, y, f"Address: {profile[6]}")
    y -= 16
    c.drawString(50, y, f"GSTIN: {profile[7]}")

    y -= 30
    c.line(50, y, 545, y)

    y -= 35
    c.setFont("Helvetica-Bold", 18)
    c.drawString(50, y, "PAYMENT RECEIPT")

    y -= 30
    c.setFont("Helvetica", 12)
    c.drawString(50, y, f"Receipt No: RCPT-{receipt[0]}")
    y -= 20
    c.drawString(50, y, f"Date: {receipt[1]}")

    y -= 35
    c.setFont("Helvetica-Bold", 14)
    c.drawString(50, y, "Customer Details")

    y -= 25
    c.setFont("Helvetica", 12)
    c.drawString(50, y, f"Name: {receipt[9]}")
    y -= 20
    c.drawString(50, y, f"Phone: {receipt[10]}")
    y -= 20
    c.drawString(50, y, f"Email: {receipt[11]}")
    y -= 20
    c.drawString(50, y, f"Address: {receipt[12]}")

    y -= 35
    c.setFont("Helvetica-Bold", 14)
    c.drawString(50, y, "Payment Details")

    y -= 25
    c.setFont("Helvetica", 12)
    c.drawString(50, y, f"Amount Received: Rs. {receipt[5]}")
    y -= 20
    c.drawString(50, y, f"Payment Method: {receipt[7]}")
    y -= 20
    c.drawString(50, y, f"Remaining Balance: Rs. {receipt[6]}")
    y -= 20
    c.drawString(50, y, f"Note: {receipt[8]}")

    y -= 50
    c.setFont("Helvetica", 10)
    c.drawString(50, y, "Thank you for your payment!")

    c.save()

    return send_file(receipt_path, as_attachment=True)


# ---------------- PRODUCTS ----------------

@app.route("/products")
@login_required
def products():
    user_id = current_user_id()
    search = request.args.get("search", "")

    conn = get_db_connection()
    cursor = conn.cursor()

    if search:
        cursor.execute("""
            SELECT * FROM products
            WHERE user_id = ?
            AND (name LIKE ? OR category LIKE ? OR hsn_code LIKE ?)
        """, (
            user_id,
            f"%{search}%",
            f"%{search}%",
            f"%{search}%"
        ))
    else:
        cursor.execute(
            "SELECT * FROM products WHERE user_id = ?",
            (user_id,)
        )

    products = cursor.fetchall()
    conn.close()

    return render_template("products.html", products=products, search=search)


@app.route("/add_product", methods=["POST"])
@login_required
def add_product():
    user_id = current_user_id()

    name = request.form["name"]
    category = request.form["category"]
    price = request.form["price"]
    gst_rate = request.form["gst_rate"]
    stock = request.form["stock"]
    hsn_code = request.form["hsn_code"]

    conn = get_db_connection()
    cursor = conn.cursor()

    cursor.execute("""
        INSERT INTO products (user_id, name, category, price, gst_rate, stock, hsn_code)
        VALUES (?, ?, ?, ?, ?, ?, ?)
    """, (user_id, name, category, price, gst_rate, stock, hsn_code))

    conn.commit()
    conn.close()

    return redirect("/products")


@app.route("/delete_product/<int:product_id>")
@login_required
def delete_product(product_id):
    user_id = current_user_id()

    conn = get_db_connection()
    cursor = conn.cursor()

    cursor.execute(
        "DELETE FROM products WHERE id = ? AND user_id = ?",
        (product_id, user_id)
    )

    conn.commit()
    conn.close()

    return redirect("/products")


@app.route("/edit_product/<int:product_id>")
@login_required
def edit_product(product_id):
    user_id = current_user_id()

    conn = get_db_connection()
    cursor = conn.cursor()

    cursor.execute(
        "SELECT * FROM products WHERE id = ? AND user_id = ?",
        (product_id, user_id)
    )
    product = cursor.fetchone()

    conn.close()

    if product is None:
        return "Product not found!"

    return render_template("edit_product.html", product=product)


@app.route("/update_product/<int:product_id>", methods=["POST"])
@login_required
def update_product(product_id):
    user_id = current_user_id()

    name = request.form["name"]
    category = request.form["category"]
    price = request.form["price"]
    gst_rate = request.form["gst_rate"]
    stock = request.form["stock"]
    hsn_code = request.form["hsn_code"]

    conn = get_db_connection()
    cursor = conn.cursor()

    cursor.execute("""
        UPDATE products
        SET name = ?, category = ?, price = ?, gst_rate = ?, stock = ?, hsn_code = ?
        WHERE id = ? AND user_id = ?
    """, (name, category, price, gst_rate, stock, hsn_code, product_id, user_id))

    conn.commit()
    conn.close()

    return redirect("/products")


# ---------------- LOW STOCK PAGE ----------------

@app.route("/low_stock")
@login_required
def low_stock():
    user_id = current_user_id()

    conn = get_db_connection()
    cursor = conn.cursor()

    cursor.execute("""
        SELECT * FROM products
        WHERE user_id = ?
        AND stock <= 5
        ORDER BY stock ASC
    """, (user_id,))

    products = cursor.fetchall()
    conn.close()

    return render_template("low_stock.html", products=products)


# ---------------- CREATE INVOICE ----------------

@app.route("/create_invoice")
@login_required
def create_invoice():
    user_id = current_user_id()

    conn = get_db_connection()
    cursor = conn.cursor()

    cursor.execute(
        "SELECT * FROM customers WHERE user_id = ?",
        (user_id,)
    )
    customers = cursor.fetchall()

    cursor.execute(
        "SELECT * FROM products WHERE user_id = ? AND stock > 0",
        (user_id,)
    )
    products = cursor.fetchall()

    conn.close()

    return render_template("create_invoice.html", customers=customers, products=products)


@app.route("/save_invoice", methods=["POST"])
@login_required
def save_invoice():
    user_id = current_user_id()
    customer_id = int(request.form["customer_id"])

    product_ids = request.form.getlist("product_id")
    quantities = request.form.getlist("quantity")

    payment_status = request.form["payment_status"]
    payment_method = request.form["payment_method"]
    due_date = request.form.get("due_date", "")
    entered_amount_paid = float(request.form.get("amount_paid", 0) or 0)

    if payment_status not in ["Paid", "Unpaid", "Partial"]:
        return "Invalid payment status!"

    if payment_method not in ["Cash", "UPI", "Card", "Bank Transfer", "Other"]:
        return "Invalid payment method!"

    conn = get_db_connection()
    cursor = conn.cursor()

    cursor.execute(
        "SELECT id FROM customers WHERE id = ? AND user_id = ?",
        (customer_id, user_id)
    )
    customer_check = cursor.fetchone()

    if customer_check is None:
        conn.close()
        return "Invalid customer selected!"

    invoice_items_data = []
    subtotal = 0
    gst_amount = 0
    grand_total = 0

    for product_id, quantity_value in zip(product_ids, quantities):
        if not product_id or not quantity_value:
            continue

        quantity = int(quantity_value)

        if quantity <= 0:
            conn.close()
            return "Quantity must be greater than 0!"

        cursor.execute(
            "SELECT * FROM products WHERE id = ? AND user_id = ?",
            (product_id, user_id)
        )
        product = cursor.fetchone()

        if product is None:
            conn.close()
            return "Invalid product selected!"

        # Fresh schema product indexes:
        # id=0, user_id=1, name=2, category=3, price=4, gst=5, stock=6, hsn=7
        product_price = float(product[4])
        gst_rate = float(product[5])
        current_stock = int(product[6])

        if quantity > current_stock:
            conn.close()
            return f"Not enough stock available for {product[2]}!"

        item_subtotal = product_price * quantity
        item_gst = item_subtotal * gst_rate / 100
        item_total = item_subtotal + item_gst

        subtotal += item_subtotal
        gst_amount += item_gst
        grand_total += item_total

        invoice_items_data.append({
            "product_id": int(product_id),
            "quantity": quantity,
            "price": product_price,
            "gst_rate": gst_rate,
            "total": item_total,
            "current_stock": current_stock
        })

    if len(invoice_items_data) == 0:
        conn.close()
        return "Please select at least one valid product!"

    if payment_status == "Paid":
        amount_paid = grand_total
        balance_amount = 0
        due_date = ""

    elif payment_status == "Unpaid":
        amount_paid = 0
        balance_amount = grand_total

    else:
        amount_paid = entered_amount_paid

        if amount_paid <= 0:
            conn.close()
            return "For partial payment, paid amount must be greater than 0!"

        if amount_paid >= grand_total:
            conn.close()
            return "For partial payment, paid amount must be less than grand total!"

        balance_amount = grand_total - amount_paid

    invoice_number = "INV-" + datetime.now().strftime("%Y%m%d%H%M%S")
    invoice_date = datetime.now().strftime("%d-%m-%Y %H:%M:%S")

    cursor.execute("""
        INSERT INTO invoices (
            user_id, invoice_number, customer_id, invoice_date,
            subtotal, gst_amount, grand_total,
            payment_status, amount_paid, balance_amount,
            payment_method, due_date, is_cancelled
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    """, (
        user_id, invoice_number, customer_id, invoice_date,
        subtotal, gst_amount, grand_total,
        payment_status, amount_paid, balance_amount,
        payment_method, due_date, 0
    ))

    invoice_id = cursor.lastrowid

    for item in invoice_items_data:
        cursor.execute("""
            INSERT INTO invoice_items (
                invoice_id, product_id, quantity,
                price, gst_rate, total
            )
            VALUES (?, ?, ?, ?, ?, ?)
        """, (
            invoice_id,
            item["product_id"],
            item["quantity"],
            item["price"],
            item["gst_rate"],
            item["total"]
        ))

        new_stock = item["current_stock"] - item["quantity"]

        cursor.execute("""
            UPDATE products
            SET stock = ?
            WHERE id = ? AND user_id = ?
        """, (new_stock, item["product_id"], user_id))

    if balance_amount > 0:
        add_ledger_entry(
            cursor=cursor,
            user_id=user_id,
            customer_id=customer_id,
            invoice_id=invoice_id,
            entry_type="Invoice Due",
            description=f"Pending balance from invoice {invoice_number}",
            debit=balance_amount,
            credit=0,
            payment_method=payment_method,
            note=f"Invoice total: ₹{grand_total}, Paid: ₹{amount_paid}"
        )

    conn.commit()
    conn.close()

    return redirect(f"/invoice/{invoice_id}")


# ---------------- VIEW SINGLE INVOICE ----------------

@app.route("/invoice/<int:invoice_id>")
@login_required
def view_invoice(invoice_id):
    user_id = current_user_id()

    conn = get_db_connection()
    cursor = conn.cursor()

    cursor.execute(
        "SELECT * FROM business_profile WHERE user_id = ? LIMIT 1",
        (user_id,)
    )
    profile = cursor.fetchone()

    cursor.execute("""
        SELECT invoices.id, invoices.invoice_number, invoices.invoice_date,
               invoices.subtotal, invoices.gst_amount, invoices.grand_total,
               customers.name, customers.phone, customers.email,
               customers.address, customers.gstin,
               invoices.payment_status, invoices.amount_paid, invoices.balance_amount,
               invoices.payment_method, invoices.due_date, customers.id,
               invoices.is_cancelled, invoices.cancel_date
        FROM invoices
        JOIN customers ON invoices.customer_id = customers.id
        WHERE invoices.id = ?
        AND invoices.user_id = ?
    """, (invoice_id, user_id))

    invoice = cursor.fetchone()

    if invoice is None:
        conn.close()
        return "Invoice not found!"

    cursor.execute("""
        SELECT products.name, products.hsn_code, invoice_items.quantity,
               invoice_items.price, invoice_items.gst_rate, invoice_items.total
        FROM invoice_items
        JOIN products ON invoice_items.product_id = products.id
        WHERE invoice_items.invoice_id = ?
        AND products.user_id = ?
    """, (invoice_id, user_id))

    items = cursor.fetchall()

    conn.close()

    return render_template("invoice.html", invoice=invoice, items=items, profile=profile)


# ---------------- INVOICE HISTORY ----------------

@app.route("/invoices")
@login_required
def invoices():
    user_id = current_user_id()

    search = request.args.get("search", "")
    status = request.args.get("status", "")
    method = request.args.get("method", "")
    from_date = request.args.get("from_date", "")
    to_date = request.args.get("to_date", "")

    conn = get_db_connection()
    cursor = conn.cursor()

    query = """
        SELECT invoices.id, invoices.invoice_number, invoices.invoice_date,
               customers.name, invoices.subtotal, invoices.gst_amount,
               invoices.grand_total, invoices.payment_status,
               invoices.amount_paid, invoices.balance_amount,
               invoices.payment_method, invoices.due_date,
               invoices.is_cancelled
        FROM invoices
        JOIN customers ON invoices.customer_id = customers.id
        WHERE invoices.user_id = ?
    """

    params = [user_id]

    if search:
        query += " AND (invoices.invoice_number LIKE ? OR customers.name LIKE ?)"
        params.extend([f"%{search}%", f"%{search}%"])

    if status:
        if status == "Cancelled":
            query += " AND invoices.is_cancelled = 1"
        else:
            query += " AND invoices.payment_status = ? AND invoices.is_cancelled = 0"
            params.append(status)

    if method:
        query += " AND invoices.payment_method = ?"
        params.append(method)

    if from_date:
        query += """
            AND date(substr(invoices.invoice_date, 7, 4) || '-' || substr(invoices.invoice_date, 4, 2) || '-' || substr(invoices.invoice_date, 1, 2)) >= date(?)
        """
        params.append(from_date)

    if to_date:
        query += """
            AND date(substr(invoices.invoice_date, 7, 4) || '-' || substr(invoices.invoice_date, 4, 2) || '-' || substr(invoices.invoice_date, 1, 2)) <= date(?)
        """
        params.append(to_date)

    query += " ORDER BY invoices.id DESC"

    cursor.execute(query, params)
    invoices = cursor.fetchall()

    conn.close()

    return render_template(
        "invoices.html",
        invoices=invoices,
        search=search,
        status=status,
        method=method,
        from_date=from_date,
        to_date=to_date
    )


@app.route("/update_payment_status/<int:invoice_id>", methods=["POST"])
@login_required
def update_payment_status(invoice_id):
    user_id = current_user_id()

    payment_status = request.form["payment_status"]
    payment_method = request.form["payment_method"]
    due_date = request.form.get("due_date", "")
    entered_amount_paid = float(request.form.get("amount_paid", 0) or 0)

    conn = get_db_connection()
    cursor = conn.cursor()

    cursor.execute("""
        SELECT customer_id, invoice_number, grand_total, amount_paid, balance_amount, is_cancelled
        FROM invoices
        WHERE id = ? AND user_id = ?
    """, (invoice_id, user_id))

    result = cursor.fetchone()

    if result is None:
        conn.close()
        return "Invoice not found!"

    if result[5] == 1:
        conn.close()
        return "Cancelled invoice cannot be updated!"

    customer_id = result[0]
    invoice_number = result[1]
    grand_total = float(result[2])
    old_balance_amount = float(result[4] or 0)

    if payment_status == "Paid":
        amount_paid = grand_total
        balance_amount = 0
        due_date = ""

    elif payment_status == "Unpaid":
        amount_paid = 0
        balance_amount = grand_total

    else:
        amount_paid = entered_amount_paid

        if amount_paid <= 0:
            conn.close()
            return "For partial payment, paid amount must be greater than 0!"

        if amount_paid >= grand_total:
            conn.close()
            return "For partial payment, paid amount must be less than grand total!"

        balance_amount = grand_total - amount_paid

    cursor.execute("""
        UPDATE invoices
        SET payment_status = ?, amount_paid = ?, balance_amount = ?,
            payment_method = ?, due_date = ?
        WHERE id = ? AND user_id = ?
    """, (
        payment_status, amount_paid, balance_amount,
        payment_method, due_date, invoice_id, user_id
    ))

    difference = balance_amount - old_balance_amount

    if difference > 0:
        add_ledger_entry(
            cursor=cursor,
            user_id=user_id,
            customer_id=customer_id,
            invoice_id=invoice_id,
            entry_type="Invoice Balance Updated",
            description=f"Balance increased for invoice {invoice_number}",
            debit=difference,
            credit=0,
            payment_method=payment_method,
            note="Invoice payment status updated"
        )

    elif difference < 0:
        add_ledger_entry(
            cursor=cursor,
            user_id=user_id,
            customer_id=customer_id,
            invoice_id=invoice_id,
            entry_type="Invoice Payment Updated",
            description=f"Balance reduced for invoice {invoice_number}",
            debit=0,
            credit=abs(difference),
            payment_method=payment_method,
            note="Invoice payment status updated"
        )

    conn.commit()
    conn.close()

    return redirect("/invoices")


@app.route("/cancel_invoice/<int:invoice_id>")
@login_required
def cancel_invoice(invoice_id):
    user_id = current_user_id()

    conn = get_db_connection()
    cursor = conn.cursor()

    cursor.execute("""
        SELECT id, customer_id, invoice_number, balance_amount, is_cancelled
        FROM invoices
        WHERE id = ? AND user_id = ?
    """, (invoice_id, user_id))

    invoice = cursor.fetchone()

    if invoice is None:
        conn.close()
        return "Invoice not found!"

    if invoice[4] == 1:
        conn.close()
        return "Invoice is already cancelled!"

    cursor.execute("""
        SELECT invoice_items.product_id, invoice_items.quantity
        FROM invoice_items
        JOIN products ON invoice_items.product_id = products.id
        WHERE invoice_items.invoice_id = ?
        AND products.user_id = ?
    """, (invoice_id, user_id))

    items = cursor.fetchall()

    for item in items:
        product_id = item[0]
        quantity = item[1]

        cursor.execute("""
            UPDATE products
            SET stock = stock + ?
            WHERE id = ? AND user_id = ?
        """, (quantity, product_id, user_id))

    customer_id = invoice[1]
    invoice_number = invoice[2]
    old_balance = float(invoice[3] or 0)

    if old_balance > 0:
        add_ledger_entry(
            cursor=cursor,
            user_id=user_id,
            customer_id=customer_id,
            invoice_id=invoice_id,
            entry_type="Invoice Cancelled",
            description=f"Invoice {invoice_number} cancelled",
            debit=0,
            credit=old_balance,
            payment_method="Adjustment",
            note="Pending amount removed due to invoice cancellation"
        )

    cancel_date = datetime.now().strftime("%d-%m-%Y %H:%M:%S")

    cursor.execute("""
        UPDATE invoices
        SET is_cancelled = 1,
            cancel_date = ?,
            payment_status = 'Cancelled',
            amount_paid = 0,
            balance_amount = 0
        WHERE id = ? AND user_id = ?
    """, (cancel_date, invoice_id, user_id))

    conn.commit()
    conn.close()

    return redirect("/invoices")


# ---------------- SALES REPORT ----------------

@app.route("/reports")
@login_required
def reports():
    user_id = current_user_id()

    conn = get_db_connection()
    cursor = conn.cursor()

    cursor.execute(
        "SELECT COUNT(*) FROM invoices WHERE user_id = ? AND is_cancelled = 0",
        (user_id,)
    )
    total_invoices = cursor.fetchone()[0]

    cursor.execute(
        "SELECT SUM(grand_total) FROM invoices WHERE user_id = ? AND is_cancelled = 0",
        (user_id,)
    )
    total_sales = cursor.fetchone()[0] or 0

    cursor.execute(
        "SELECT SUM(gst_amount) FROM invoices WHERE user_id = ? AND is_cancelled = 0",
        (user_id,)
    )
    total_gst = cursor.fetchone()[0] or 0

    cursor.execute(
        "SELECT SUM(amount_paid) FROM invoices WHERE user_id = ? AND is_cancelled = 0",
        (user_id,)
    )
    total_paid = cursor.fetchone()[0] or 0

    cursor.execute(
        "SELECT SUM(balance_amount) FROM invoices WHERE user_id = ? AND is_cancelled = 0",
        (user_id,)
    )
    total_balance = cursor.fetchone()[0] or 0

    cursor.execute("""
        SELECT COUNT(*) FROM invoices
        WHERE user_id = ? AND payment_status = 'Paid' AND is_cancelled = 0
    """, (user_id,))
    paid_count = cursor.fetchone()[0]

    cursor.execute("""
        SELECT COUNT(*) FROM invoices
        WHERE user_id = ? AND payment_status = 'Unpaid' AND is_cancelled = 0
    """, (user_id,))
    unpaid_count = cursor.fetchone()[0]

    cursor.execute("""
        SELECT COUNT(*) FROM invoices
        WHERE user_id = ? AND payment_status = 'Partial' AND is_cancelled = 0
    """, (user_id,))
    partial_count = cursor.fetchone()[0]

    cursor.execute(
        "SELECT COUNT(*) FROM invoices WHERE user_id = ? AND is_cancelled = 1",
        (user_id,)
    )
    cancelled_count = cursor.fetchone()[0]

    cursor.execute("""
        SELECT invoices.invoice_number, invoices.invoice_date, customers.name,
               invoices.grand_total, invoices.amount_paid, invoices.balance_amount,
               invoices.payment_status, invoices.payment_method, invoices.due_date
        FROM invoices
        JOIN customers ON invoices.customer_id = customers.id
        WHERE invoices.user_id = ?
        AND invoices.is_cancelled = 0
        ORDER BY invoices.id DESC
    """, (user_id,))
    invoice_reports = cursor.fetchall()

    cursor.execute("""
        SELECT products.name,
               products.category,
               SUM(invoice_items.quantity) AS total_quantity,
               SUM(invoice_items.total) AS total_amount
        FROM invoice_items
        JOIN products ON invoice_items.product_id = products.id
        JOIN invoices ON invoice_items.invoice_id = invoices.id
        WHERE invoices.user_id = ?
        AND invoices.is_cancelled = 0
        GROUP BY products.id
        ORDER BY total_quantity DESC
    """, (user_id,))
    product_sales = cursor.fetchall()

    conn.close()

    return render_template(
        "reports.html",
        total_invoices=total_invoices,
        total_sales=total_sales,
        total_gst=total_gst,
        total_paid=total_paid,
        total_balance=total_balance,
        paid_count=paid_count,
        unpaid_count=unpaid_count,
        partial_count=partial_count,
        cancelled_count=cancelled_count,
        invoice_reports=invoice_reports,
        product_sales=product_sales
    )


# ---------------- DOWNLOAD INVOICE PDF ----------------

@app.route("/download_invoice/<int:invoice_id>")
@login_required
def download_invoice(invoice_id):
    user_id = current_user_id()

    conn = get_db_connection()
    cursor = conn.cursor()

    cursor.execute(
        "SELECT * FROM business_profile WHERE user_id = ? LIMIT 1",
        (user_id,)
    )
    profile = cursor.fetchone()

    cursor.execute("""
        SELECT invoices.id, invoices.invoice_number, invoices.invoice_date,
               invoices.subtotal, invoices.gst_amount, invoices.grand_total,
               customers.name, customers.phone, customers.email,
               customers.address, customers.gstin,
               invoices.payment_status, invoices.amount_paid, invoices.balance_amount,
               invoices.payment_method, invoices.due_date,
               invoices.is_cancelled, invoices.cancel_date
        FROM invoices
        JOIN customers ON invoices.customer_id = customers.id
        WHERE invoices.id = ?
        AND invoices.user_id = ?
    """, (invoice_id, user_id))

    invoice = cursor.fetchone()

    if invoice is None:
        conn.close()
        return "Invoice not found!"

    cursor.execute("""
        SELECT products.name, products.hsn_code, invoice_items.quantity,
               invoice_items.price, invoice_items.gst_rate, invoice_items.total
        FROM invoice_items
        JOIN products ON invoice_items.product_id = products.id
        WHERE invoice_items.invoice_id = ?
        AND products.user_id = ?
    """, (invoice_id, user_id))

    items = cursor.fetchall()
    conn.close()

    if not os.path.exists("invoices"):
        os.makedirs("invoices")

    pdf_path = f"invoices/{user_id}_{invoice[1]}.pdf"

    c = canvas.Canvas(pdf_path, pagesize=A4)
    width, height = A4
    y = height - 40

    c.setFont("Helvetica-Bold", 20)
    c.drawString(50, y, str(profile[2]))

    y -= 20
    c.setFont("Helvetica", 10)
    c.drawString(50, y, f"Owner: {profile[3]} | Phone: {profile[4]}")
    y -= 15
    c.drawString(50, y, f"Email: {profile[5]}")
    y -= 15
    c.drawString(50, y, f"Address: {profile[6]}")
    y -= 15
    c.drawString(50, y, f"GSTIN: {profile[7]} | UPI: {profile[8]}")

    y -= 25
    c.line(50, y, 545, y)
    y -= 25

    c.setFont("Helvetica-Bold", 16)
    if invoice[16] == 1:
        c.drawString(50, y, "CANCELLED INVOICE")
    else:
        c.drawString(50, y, "INVOICE")

    y -= 25
    c.setFont("Helvetica", 11)
    c.drawString(50, y, f"Invoice No: {invoice[1]}")
    c.drawString(330, y, f"Date: {invoice[2]}")

    y -= 20
    c.drawString(50, y, f"Payment Status: {invoice[11]}")
    c.drawString(330, y, f"Payment Method: {invoice[14]}")

    y -= 20
    c.drawString(50, y, f"Due Date: {invoice[15] if invoice[15] else 'N/A'}")

    if invoice[16] == 1:
        y -= 20
        c.drawString(50, y, f"Cancelled On: {invoice[17]}")

    y -= 30

    c.setFont("Helvetica-Bold", 13)
    c.drawString(50, y, "Customer Details")

    y -= 20
    c.setFont("Helvetica", 10)
    c.drawString(50, y, f"Name: {invoice[6]}")
    y -= 15
    c.drawString(50, y, f"Phone: {invoice[7]}")
    y -= 15
    c.drawString(50, y, f"Email: {invoice[8]}")
    y -= 15
    c.drawString(50, y, f"Address: {invoice[9]}")
    y -= 15
    c.drawString(50, y, f"GSTIN: {invoice[10]}")

    y -= 30

    c.setFont("Helvetica-Bold", 12)
    c.drawString(50, y, "Product Details")

    y -= 25

    c.setFont("Helvetica-Bold", 9)
    c.drawString(50, y, "Product")
    c.drawString(170, y, "HSN")
    c.drawString(230, y, "Qty")
    c.drawString(280, y, "Price")
    c.drawString(340, y, "GST")
    c.drawString(400, y, "Total")

    y -= 10
    c.line(50, y, 545, y)
    y -= 18

    c.setFont("Helvetica", 9)

    for item in items:
        c.drawString(50, y, str(item[0]))
        c.drawString(170, y, str(item[1]))
        c.drawString(230, y, str(item[2]))
        c.drawString(280, y, f"Rs. {item[3]}")
        c.drawString(340, y, f"{item[4]}%")
        c.drawString(400, y, f"Rs. {item[5]}")
        y -= 18

        if y < 120:
            c.showPage()
            y = height - 50

    y -= 20
    c.line(300, y, 545, y)
    y -= 20

    c.setFont("Helvetica-Bold", 11)
    c.drawString(330, y, f"Subtotal: Rs. {invoice[3]}")
    y -= 18
    c.drawString(330, y, f"GST Amount: Rs. {invoice[4]}")
    y -= 18
    c.drawString(330, y, f"Grand Total: Rs. {invoice[5]}")
    y -= 18
    c.drawString(330, y, f"Paid Amount: Rs. {invoice[12]}")
    y -= 18
    c.drawString(330, y, f"Balance: Rs. {invoice[13]}")

    y -= 35

    c.setFont("Helvetica", 10)
    c.drawString(50, y, f"Bank Details: {profile[9]}")
    y -= 18
    c.drawString(50, y, "Thank you for your business!")

    c.save()

    return send_file(pdf_path, as_attachment=True)


# ---------------- USER-WISE BACKUP DATABASE ----------------

@app.route("/download_backup")
@login_required
def download_backup():
    user_id = current_user_id()

    if not os.path.exists("backups"):
        os.makedirs("backups")

    backup_name = "billing_backup_user_" + str(user_id) + "_" + datetime.now().strftime("%Y%m%d_%H%M%S") + ".db"
    backup_path = os.path.join("backups", backup_name)

    shutil.copy("billing.db", backup_path)

    return send_file(backup_path, as_attachment=True)


# ---------------- RUN APP ----------------

if __name__ == "__main__":
    init_db()
    app.run(debug=True)