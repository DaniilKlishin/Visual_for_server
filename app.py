# app.py
from flask import Flask, render_template, request, jsonify
from flask_socketio import SocketIO
import subprocess
import shlex
import pty
import os
import select
import termios
import tty
import fcntl
import struct

app = Flask(__name__)
socketio = SocketIO(app, cors_allowed_origins="*")

# ←←← САМОЕ ВАЖНОЕ — список РАЗРЕШЁННЫХ команд! ←←←
ALLOWED_COMMANDS = {
    "sudo systemctl restart nginx":      ["sudo", "systemctl", "restart", "nginx"],
    "sudo systemctl status nginx":       ["sudo", "systemctl", "status", "nginx", "--no-pager", "-l"],
    "free -h":                           ["free", "-h"],
    "uptime":                            ["uptime"],
    "tmux":                              ["tmux"],
    "ls -la":                            ["ls", "-la"],   
    # можно добавить свои
}

# ──── Терминал ────────────────────────────────────────────────
fd = None
child_pid = None

def set_winsize(fd, row, col):
    winsize = struct.pack("HHHH", row, col, 0, 0)
    fcntl.ioctl(fd, termios.TIOCSWINSZ, winsize)

@socketio.on('connect', namespace='/pty')
def pty_connect():
    global fd, child_pid

    (child_pid, fd) = pty.fork()

    if child_pid == 0:  # ребёнок
        os.execvp("bash", ["bash"])
        # или zsh, fish и т.д.

    # родитель
    socketio.start_background_task(read_and_forward_pty_output)

def read_and_forward_pty_output():
    while True:
        try:
            readable, _, _ = select.select([fd], [], [], 0.1)
            if fd in readable:
                data = os.read(fd, 1024)
                if not data:
                    break
                socketio.emit("pty-output", data.decode(errors="ignore"), namespace='/pty')
        except Exception:
            break

@socketio.on('pty-input', namespace='/pty')
def pty_input(data):
    if fd:
        os.write(fd, data.encode())

@socketio.on('resize', namespace='/pty')
def resize(data):
    if fd:
        set_winsize(fd, data['rows'], data['cols'])

@app.route('/terminal')
def terminal_page():
    return render_template('terminal.html')   # там xterm.js + socket.io-client

@app.route('/')
def index():
    return render_template('index.html')

@app.route('/run', methods=['POST'])
def run_command():
    try:
        data = request.get_json()
        user_cmd = data.get('cmd', '').strip()

        if not user_cmd:
            return jsonify({"error": "Команда не передана"}), 400

        # Проверяем, есть ли такая команда в белом списке
        if user_cmd not in ALLOWED_COMMANDS:
            return jsonify({"error": "Команда не разрешена"}), 403

        # Берём безопасный разобранный список аргументов
        cmd_list = ALLOWED_COMMANDS[user_cmd]

        # Выполняем команду
        result = subprocess.run(
            cmd_list,
            capture_output=True,
            text=True,
            timeout=15          # защита от зависших команд
        )

        output = result.stdout.strip()
        error = result.stderr.strip()

        if result.returncode != 0:
            return jsonify({
                "error": f"Код возврата {result.returncode}",
                "stderr": error or "Нет сообщения об ошибке"
            }), 500

        return jsonify({"output": output or "(команда выполнена без вывода)"})

    except subprocess.TimeoutExpired:
        return jsonify({"error": "Команда выполнялась слишком долго"}), 504
    except Exception as e:
        return jsonify({"error": str(e)}), 500


if __name__ == '__main__':
    socketio.run(app, debug=True, host='0.0.0.0', port=5001, allow_unsafe_werkzeug=True)
