import sqlite3

def init_db(db_name="crime_date.db"):
    conn = sqlite3.connect(db_name)
    cursor = conn.cursor()
    cursor.execute('''
    CREATE TABLE IF NOT EXISTS crimes (
        id INTEGER PRIMARY KEY,
        date TEXT,
        location TEXT,
        description TEXT
    )
    ''')
    conn.commit()
    conn.close()

    if __name__ == "__main__":
        init_db()