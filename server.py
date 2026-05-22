import os
import json
import sqlite3
from flask import Flask, request, jsonify, send_from_directory
from flask_cors import CORS

app = Flask(__name__, static_folder='static')
CORS(app)

DB_PATH = '/data/tasks.db'

DEFAULT_STATE = {
    "done": [],
    "deck": [],
    "pinned": None,
    "supplies": {
        "AutoZone": [],
        "Amazon": [],
        "Home Depot": [],
        "RockAuto": [],
        "Other": []
    }
}


def get_db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
    conn = get_db()
    conn.execute('''
        CREATE TABLE IF NOT EXISTS state (
            id INTEGER PRIMARY KEY DEFAULT 1,
            data TEXT NOT NULL,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    ''')
    row = conn.execute('SELECT id FROM state WHERE id = 1').fetchone()
    if not row:
        conn.execute(
            'INSERT INTO state (id, data) VALUES (1, ?)',
            [json.dumps(DEFAULT_STATE)]
        )
    conn.commit()
    conn.close()


@app.route('/')
def index():
    return send_from_directory('static', 'index.html')


@app.route('/health')
def health():
    return jsonify({"status": "ok"})


@app.route('/api/state', methods=['GET'])
def get_state():
    conn = get_db()
    row = conn.execute('SELECT data FROM state WHERE id = 1').fetchone()
    conn.close()
    if row:
        return jsonify(json.loads(row['data']))
    return jsonify(DEFAULT_STATE)


@app.route('/api/state', methods=['POST'])
def set_state():
    data = request.get_json()
    if not data:
        return jsonify({"error": "No data"}), 400
    conn = get_db()
    conn.execute(
        'INSERT OR REPLACE INTO state (id, data, updated_at) VALUES (1, ?, CURRENT_TIMESTAMP)',
        [json.dumps(data)]
    )
    conn.commit()
    conn.close()
    return jsonify({"status": "saved"})


if __name__ == '__main__':
    init_db()
    port = int(os.environ.get('PORT', 5000))
    app.run(host='0.0.0.0', port=port)
