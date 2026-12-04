
from flask import Flask, render_template, request, redirect, url_for, flash, Response
import sqlite3, csv, io, calendar
from pathlib import Path
from datetime import date
from decimal import Decimal, InvalidOperation
import os

app = Flask(__name__)
app.secret_key = os.environ.get('SECRET_KEY', 'local-demo-only')

DB = Path(__file__).with_name('moneyflow.db')

CATEGORIES = [
    'Salary', 'Other income', 'Housing', 'Food',
    'Transport', 'Shopping', 'Entertainment',
    'Education', 'Health', 'Other'
]

COLORS = [
    '#10b981', '#d4af37', '#60a5fa', '#a78bfa',
    '#fb7185', '#38bdf8', '#f59e0b', '#94a3b8',
    '#2dd4bf', '#c084fc'
]


# DATABASE

def connect():
    db = sqlite3.connect(DB)
    db.row_factory = sqlite3.Row
    return db


def init_db():
    with connect() as db:
        db.executescript('''
            CREATE TABLE IF NOT EXISTS transactions(
                id INTEGER PRIMARY KEY,
                title TEXT NOT NULL,
                kind TEXT NOT NULL,
                category TEXT NOT NULL,
                cents INTEGER NOT NULL,
                day TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS budgets(
                category TEXT PRIMARY KEY,
                cents INTEGER NOT NULL
            );

            CREATE TABLE IF NOT EXISTS goals(
                id INTEGER PRIMARY KEY,
                title TEXT NOT NULL,
                target INTEGER NOT NULL,
                saved INTEGER NOT NULL DEFAULT 0
            );
        ''')


# FINANCIAL FUNCTIONS

def money(value):
    return f'€{value/100:,.2f}'


app.jinja_env.filters['money'] = money


def cents(value, zero=False):
    n = Decimal(value)

    if (
        not n.is_finite()
        or n > 100000000
        or n < 0
        or (not zero and n == 0)
        or n != n.quantize(Decimal('.01'))
    ):
        raise ValueError(
            'Enter a valid amount with at most two decimal places.'
        )

    return int(n * 100)


def title(value):
    value = value.strip()

    if not value or len(value) > 100:
        raise ValueError('Enter a name of 1–100 characters.')

    return value


def selected_month():
    m = request.args.get(
        'month', date.today().strftime('%Y-%m')
    )

    try:
        if date.fromisoformat(m + '-01').strftime('%Y-%m') != m:
            raise ValueError()

    except ValueError:
        m = date.today().strftime('%Y-%m')

    return m


def filtered(db, month):
    q = request.args.get('q', '').strip()
    kind = request.args.get('kind', 'all')

    return db.execute(
        '''
        SELECT * FROM transactions
        WHERE substr(day,1,7)=?
        AND (title LIKE ? OR category LIKE ?)
        AND (?="all" OR kind=?)
        ORDER BY day DESC,id DESC
        ''',
        (month, '%' + q + '%', '%' + q + '%', kind, kind)
    ).fetchall()


# MAIN DASHBOARD

@app.route('/')
def index():
    month = selected_month()

    with connect() as db:
        rows = db.execute(
            'SELECT * FROM transactions WHERE substr(day,1,7)=?',
            (month,)
        ).fetchall()

        balance = db.execute(
            """
            SELECT COALESCE(
                SUM(CASE WHEN kind='income'
                THEN cents ELSE -cents END),0
            ) FROM transactions
            """
        ).fetchone()[0]

        transactions = filtered(db, month)

        budgets = db.execute(
            'SELECT * FROM budgets ORDER BY category'
        ).fetchall()

        goals = db.execute(
            'SELECT * FROM goals ORDER BY id'
        ).fetchall()

        edit = db.execute(
            'SELECT * FROM transactions WHERE id=?',
            (request.args.get('edit', type=int),)
        ).fetchone()

    income = sum(
        r['cents'] for r in rows if r['kind'] == 'income'
    )

    expenses = sum(
        r['cents'] for r in rows if r['kind'] == 'expense'
    )

    spending = {
        c: sum(
            r['cents'] for r in rows
            if r['kind'] == 'expense' and r['category'] == c
        )
        for c in CATEGORIES
    }

    breakdown = [
        (c, v, COLORS[i])
        for i, (c, v) in enumerate(spending.items())
        if v
    ]

    stops = []
    start = 0

    for c, v, color in breakdown:
        end = start + v / expenses * 100
        stops.append(f'{color} {start:.4f}% {end:.4f}%')
        start = end

    gradient = (
        'conic-gradient(' + ','.join(stops) + ')'
        if stops else '#263449'
    )

    rate = (
        round((income - expenses) / income * 100, 1)
        if income else None
    )

    # Illustrative budgeting score, not a credit rating
    score = (
        max(0, min(100, round(50 + rate * 2)))
        if rate is not None else None
    )

    return render_template(
        'index.html',
        month=month,
        month_label=calendar.month_name[int(month[5:])],
        today=date.today().isoformat(),
        income=income,
        expenses=expenses,
        balance=balance,
        rate=rate,
        score=score,
        spending=spending,
        breakdown=breakdown,
        gradient=gradient,
        budgets=budgets,
        goals=goals,
        transactions=transactions,
        categories=CATEGORIES,
        edit=edit,
        q=request.args.get('q', ''),
        kind=request.args.get('kind', 'all')
    )


# ADD AND EDIT TRANSACTIONS

@app.post('/transaction')
def transaction():
    try:
        name = title(request.form['title'])
        kind = request.form['kind']
        category = request.form['category']
        amount = cents(request.form['amount'])
        day = date.fromisoformat(
            request.form['day']
        ).isoformat()

        if kind not in ('income', 'expense') or category not in CATEGORIES:
            raise ValueError('Invalid category or type.')

        with connect() as db:
            if request.form.get('id'):
                db.execute(
                    '''
                    UPDATE transactions
                    SET title=?,kind=?,category=?,cents=?,day=?
                    WHERE id=?
                    ''',
                    (
                        name, kind, category, amount, day,
                        int(request.form['id'])
                    )
                )

            else:
                db.execute(
                    '''
                    INSERT INTO transactions
                    (title,kind,category,cents,day)
                    VALUES(?,?,?,?,?)
                    ''',
                    (name, kind, category, amount, day)
                )

        flash('Transaction saved.')

        return redirect(
            url_for('index', month=day[:7]) + '#transactions'
        )

    except (ValueError, InvalidOperation, KeyError):
        flash('Check the name, date and amount.')
        return redirect(url_for('index') + '#entry')


# MONTHLY BUDGETS

@app.post('/budget')
def budget():
    try:
        category = request.form['category']
        amount = cents(request.form['amount'])

        if category not in CATEGORIES:
            raise ValueError()

        with connect() as db:
            db.execute(
                '''
                INSERT INTO budgets VALUES(?,?)
                ON CONFLICT(category)
                DO UPDATE SET cents=excluded.cents
                ''',
                (category, amount)
            )

        flash('Monthly budget saved.')

    except (ValueError, InvalidOperation, KeyError):
        flash('Enter a valid budget.')

    return redirect(
        url_for('index', month=selected_month()) + '#budgets'
    )


# SAVINGS GOALS

@app.post('/goal')
def goal():
    try:
        name = title(request.form['title'])
        target = cents(request.form['target'])
        saved = cents(request.form['saved'], True)

        with connect() as db:
            db.execute(
                '''
                INSERT INTO goals(title,target,saved)
                VALUES(?,?,?)
                ''',
                (name, target, saved)
            )

        flash('Goal created.')

    except (ValueError, InvalidOperation, KeyError):
        flash('Check the goal amounts.')

    return redirect(url_for('index') + '#goals')


@app.post('/goal/<int:id>')
def contribute(id):
    try:
        amount = cents(request.form['amount'])

        with connect() as db:
            db.execute(
                'UPDATE goals SET saved=saved+? WHERE id=?',
                (amount, id)
            )

        flash('Savings progress updated.')

    except (ValueError, InvalidOperation, KeyError):
        flash('Enter a valid contribution.')

    return redirect(url_for('index') + '#goals')


# DELETE RECORDS

@app.post('/delete/<kind>/<id>')
def delete(kind, id):
    tables = {
        'transaction': ('transactions', 'id'),
        'goal': ('goals', 'id'),
        'budget': ('budgets', 'category')
    }

    if kind not in tables:
        return 'Not found', 404

    table, key = tables[kind]

    with connect() as db:
        db.execute(
            f'DELETE FROM {table} WHERE {key}=?',
            (id,)
        )

    return redirect(
        url_for('index', month=selected_month())
    )


# EXPORT CSV REPORT

@app.get('/export')
def export():
    month = selected_month()

    with connect() as db:
        rows = filtered(db, month)

    output = io.StringIO()
    writer = csv.writer(output)

    writer.writerow([
        'Date', 'Description', 'Type',
        'Category', 'Amount EUR'
    ])

    for r in rows:
        safe = lambda s: (
            "'" + s
            if s.lstrip().startswith(('=', '+', '-', '@'))
            or s.startswith(('\t', '\r', '\n'))
            else s
        )

        writer.writerow([
            r['day'],
            safe(r['title']),
            r['kind'],
            r['category'],
            f"{r['cents']/100:.2f}"
        ])

    return Response(
        output.getvalue(),
        mimetype='text/csv',
        headers={
            'Content-Disposition':
            f'attachment; filename=moneyflow-{month}.csv'
        }
    )



# START APPLICATION

if __name__ == '__main__':
    init_db()
    app.run(host='127.0.0.1', port=5001, debug=True)

