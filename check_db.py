import sqlite3
import os

DB_NAME = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'db.sqlite3')

def check_tables():
    conn = None
    try:
        conn = sqlite3.connect(DB_NAME)
        cursor = conn.cursor()
        cursor.execute("SELECT name FROM sqlite_master WHERE type='table';")
        tables = cursor.fetchall()
        print(f"Tablas en {DB_NAME}:")
        for table in tables:
            print(f"- {table[0]}")
    except sqlite3.Error as e:
        print(f"Error al conectar o consultar la base de datos: {e}")
    finally:
        if conn:
            conn.close()

if __name__ == "__main__":
    check_tables()