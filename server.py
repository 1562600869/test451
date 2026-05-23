#!/usr/bin/env python3
import sqlite3
import json
import time
import threading
import urllib.request
import urllib.parse
import re
import hashlib
import signal
from http.server import HTTPServer, BaseHTTPRequestHandler
from xml.etree import ElementTree as ET
from datetime import datetime, timezone
import os
import mimetypes

DB_PATH = 'rss_reader.db'
PORT = 8080
FETCH_INTERVAL = 30 * 60

stop_event = threading.Event()


def strip_cdata(text):
    if not text:
        return text
    return re.sub(r'<!\[CDATA\[(.*?)\]\]>', r'\1', text, flags=re.DOTALL)


def get_guid(item, link):
    guid_elem = find_elem(item, ['guid', 'id'])
    if guid_elem is not None and guid_elem.text:
        return strip_cdata(guid_elem.text).strip()
    return hashlib.md5(link.encode('utf-8')).hexdigest()


def init_db():
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    c.execute('''CREATE TABLE IF NOT EXISTS feeds
                 (id INTEGER PRIMARY KEY AUTOINCREMENT,
                  title TEXT NOT NULL,
                  url TEXT NOT NULL UNIQUE,
                  last_fetched INTEGER DEFAULT 0)''')
    try:
        c.execute('''CREATE TABLE IF NOT EXISTS articles
                     (id INTEGER PRIMARY KEY AUTOINCREMENT,
                      feed_id INTEGER NOT NULL,
                      guid TEXT NOT NULL,
                      title TEXT NOT NULL,
                      link TEXT NOT NULL,
                      description TEXT,
                      pub_date INTEGER NOT NULL,
                      is_read INTEGER DEFAULT 0,
                      is_favorite INTEGER DEFAULT 0,
                      FOREIGN KEY (feed_id) REFERENCES feeds(id),
                      UNIQUE(feed_id, guid))''')
    except sqlite3.OperationalError:
        try:
            c.execute('ALTER TABLE articles ADD COLUMN guid TEXT')
        except sqlite3.OperationalError:
            pass
        try:
            c.execute('CREATE UNIQUE INDEX IF NOT EXISTS idx_articles_feed_guid ON articles(feed_id, guid)')
        except sqlite3.OperationalError:
            pass
    c.execute('''CREATE VIRTUAL TABLE IF NOT EXISTS articles_fts
                 USING fts5(title, description, content='articles', content_rowid='id')''')
    conn.commit()
    conn.close()


def get_conn():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def find_elem(parent, tag_names):
    if not isinstance(tag_names, list):
        tag_names = [tag_names]
    for tag in tag_names:
        elem = parent.find(tag)
        if elem is not None:
            return elem
        ns_tag = '{http://www.w3.org/2005/Atom}' + tag
        elem = parent.find(ns_tag)
        if elem is not None:
            return elem
        dc_tag = '{http://purl.org/dc/elements/1.1/}' + tag
        elem = parent.find(dc_tag)
        if elem is not None:
            return elem
        content_tag = '{http://purl.org/rss/1.0/modules/content/}' + tag
        elem = parent.find(content_tag)
        if elem is not None:
            return elem
    return None


def find_all_elems(parent, tag_names):
    if not isinstance(tag_names, list):
        tag_names = [tag_names]
    for tag in tag_names:
        elems = parent.findall(tag)
        if elems:
            return elems
        ns_tag = '{http://www.w3.org/2005/Atom}' + tag
        elems = parent.findall(ns_tag)
        if elems:
            return elems
    return []


def parse_rss(xml_content, feed_url):
    root = ET.fromstring(xml_content)
    items = []

    feed_title = ''
    item_elems = []

    if root.tag == 'rss':
        channel = root.find('channel')
        if channel is not None:
            title_elem = find_elem(channel, 'title')
            if title_elem is not None and title_elem.text:
                feed_title = strip_cdata(title_elem.text).strip()
            item_elems = find_all_elems(channel, 'item')
    elif 'feed' in root.tag:
        title_elem = find_elem(root, 'title')
        if title_elem is not None and title_elem.text:
            feed_title = strip_cdata(title_elem.text).strip()
        item_elems = find_all_elems(root, 'entry')

    for item in item_elems:
        title = ''
        link = ''
        description = ''
        pub_date_str = ''

        title_elem = find_elem(item, 'title')
        if title_elem is not None and title_elem.text:
            title = strip_cdata(title_elem.text).strip()

        link_elem = find_elem(item, 'link')
        if link_elem is not None:
            if 'href' in link_elem.attrib:
                link = link_elem.attrib['href']
            elif link_elem.text:
                link = strip_cdata(link_elem.text).strip()

        desc_elem = find_elem(item, ['description', 'summary', 'encoded'])
        if desc_elem is not None:
            if desc_elem.text:
                description = strip_cdata(desc_elem.text).strip()
            else:
                for child in desc_elem:
                    if child.text:
                        description += strip_cdata(child.text).strip()

        pub_elem = find_elem(item, ['pubDate', 'updated', 'published', 'date'])
        if pub_elem is not None and pub_elem.text:
            pub_date_str = strip_cdata(pub_elem.text).strip()

        pub_date_ts = parse_date(pub_date_str)

        guid = get_guid(item, link)

        if title and link:
            items.append({
                'title': title,
                'link': link,
                'description': description,
                'pub_date': pub_date_ts,
                'guid': guid
            })

    return feed_title if feed_title else feed_url, items


def parse_date(date_str):
    if not date_str:
        return int(time.time())
    formats = [
        '%a, %d %b %Y %H:%M:%S %z',
        '%a, %d %b %Y %H:%M:%S %Z',
        '%Y-%m-%dT%H:%M:%SZ',
        '%Y-%m-%dT%H:%M:%S%z',
        '%Y-%m-%dT%H:%M:%S',
        '%d %b %Y %H:%M:%S %z',
        '%Y-%m-%d %H:%M:%S',
        '%Y-%m-%d',
    ]
    for fmt in formats:
        try:
            dt = datetime.strptime(date_str, fmt)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return int(dt.timestamp())
        except ValueError:
            continue
    return int(time.time())


def fetch_feed(feed_id, feed_url):
    try:
        headers = {
            'User-Agent': 'Mozilla/5.0 (RSS Reader) Python/3.x'
        }
        req = urllib.request.Request(feed_url, headers=headers)
        with urllib.request.urlopen(req, timeout=30) as response:
            content = response.read()
            try:
                xml_content = content.decode('utf-8')
            except UnicodeDecodeError:
                xml_content = content.decode('latin-1')

        feed_title, articles = parse_rss(xml_content, feed_url)

        conn = get_conn()
        c = conn.cursor()

        if feed_title:
            c.execute('UPDATE feeds SET title = ?, last_fetched = ? WHERE id = ?',
                      (feed_title, int(time.time()), feed_id))

        for article in articles:
            try:
                c.execute('''INSERT OR IGNORE INTO articles
                            (feed_id, guid, title, link, description, pub_date)
                            VALUES (?, ?, ?, ?, ?, ?)''',
                          (feed_id, article['guid'], article['title'], article['link'],
                           article['description'], article['pub_date']))
            except sqlite3.IntegrityError:
                pass

        conn.commit()
        conn.close()
        return True
    except Exception as e:
        print(f"Error fetching feed {feed_url}: {e}")
        return False


def fetch_all_feeds():
    conn = get_conn()
    c = conn.cursor()
    feeds = c.execute('SELECT id, url FROM feeds').fetchall()
    conn.close()

    for feed in feeds:
        fetch_feed(feed['id'], feed['url'])


def background_worker():
    while not stop_event.is_set():
        try:
            fetch_all_feeds()
        except Exception as e:
            print(f"Background worker error: {e}")
        if stop_event.wait(timeout=FETCH_INTERVAL):
            break
    print("Background worker stopped gracefully.")


class RSSHandler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        pass

    def _send_json(self, data, status=200):
        self.send_response(status)
        self.send_header('Content-Type', 'application/json; charset=utf-8')
        self.send_header('Access-Control-Allow-Origin', '*')
        self.send_header('Access-Control-Allow-Methods', 'GET, POST, PUT, DELETE, OPTIONS')
        self.send_header('Access-Control-Allow-Headers', 'Content-Type')
        self.end_headers()
        self.wfile.write(json.dumps(data, ensure_ascii=False).encode('utf-8'))

    def _send_file(self, filepath):
        if not os.path.exists(filepath) or not os.path.isfile(filepath):
            self.send_response(404)
            self.end_headers()
            return

        mime_type, _ = mimetypes.guess_type(filepath)
        if mime_type is None:
            mime_type = 'application/octet-stream'

        self.send_response(200)
        self.send_header('Content-Type', mime_type)
        self.send_header('Access-Control-Allow-Origin', '*')
        self.end_headers()

        with open(filepath, 'rb') as f:
            self.wfile.write(f.read())

    def do_OPTIONS(self):
        self.send_response(200)
        self.send_header('Access-Control-Allow-Origin', '*')
        self.send_header('Access-Control-Allow-Methods', 'GET, POST, PUT, DELETE, OPTIONS')
        self.send_header('Access-Control-Allow-Headers', 'Content-Type')
        self.end_headers()

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        query = urllib.parse.parse_qs(parsed.query)

        if path == '/' or path == '/index.html':
            self._send_file('index.html')
            return
        elif path == '/stats.html':
            self._send_file('stats.html')
            return
        elif path.endswith('.html') or path.endswith('.js') or path.endswith('.css'):
            self._send_file(path.lstrip('/'))
            return

        if path == '/api/feeds':
            conn = get_conn()
            c = conn.cursor()
            feeds = c.execute('''SELECT f.*,
                                 (SELECT COUNT(*) FROM articles a WHERE a.feed_id = f.id) as article_count,
                                 (SELECT COUNT(*) FROM articles a WHERE a.feed_id = f.id AND a.is_read = 0) as unread_count
                                 FROM feeds f ORDER BY f.title''').fetchall()
            conn.close()
            self._send_json([dict(f) for f in feeds])
            return

        if path == '/api/articles':
            conn = get_conn()
            c = conn.cursor()

            where_clauses = []
            params = []

            feed_id = query.get('feed_id', [None])[0]
            if feed_id:
                where_clauses.append('a.feed_id = ?')
                params.append(int(feed_id))

            is_read = query.get('is_read', [None])[0]
            if is_read is not None:
                where_clauses.append('a.is_read = ?')
                params.append(int(is_read))

            is_favorite = query.get('is_favorite', [None])[0]
            if is_favorite is not None:
                where_clauses.append('a.is_favorite = ?')
                params.append(int(is_favorite))

            search = query.get('search', [None])[0]
            if search:
                where_clauses.append('a.id IN (SELECT rowid FROM articles_fts WHERE articles_fts MATCH ?)')
                params.append(f'"{search}"*')

            sql = '''SELECT a.*, f.title as feed_title, f.url as feed_url
                     FROM articles a JOIN feeds f ON a.feed_id = f.id'''
            if where_clauses:
                sql += ' WHERE ' + ' AND '.join(where_clauses)
            sql += ' ORDER BY a.pub_date DESC LIMIT 200'

            articles = c.execute(sql, params).fetchall()
            conn.close()
            self._send_json([dict(a) for a in articles])
            return

        if path == '/api/stats':
            conn = get_conn()
            c = conn.cursor()
            stats = c.execute('''SELECT f.id, f.title, COUNT(a.id) as count
                                 FROM feeds f LEFT JOIN articles a ON f.id = a.feed_id
                                 GROUP BY f.id ORDER BY count DESC''').fetchall()
            conn.close()
            self._send_json([dict(s) for s in stats])
            return

        self.send_response(404)
        self.end_headers()

    def do_POST(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path

        content_length = int(self.headers.get('Content-Length', 0))
        body = self.rfile.read(content_length).decode('utf-8')
        data = json.loads(body) if body else {}

        if path == '/api/feeds':
            url = data.get('url', '').strip()
            if not url:
                self._send_json({'error': 'URL is required'}, 400)
                return

            conn = get_conn()
            c = conn.cursor()
            try:
                c.execute('INSERT INTO feeds (title, url, last_fetched) VALUES (?, ?, 0)',
                          (url, url))
                feed_id = c.lastrowid
                conn.commit()
                conn.close()
                threading.Thread(target=fetch_feed, args=(feed_id, url)).start()
                self._send_json({'id': feed_id, 'url': url, 'title': url})
            except sqlite3.IntegrityError:
                conn.close()
                self._send_json({'error': 'Feed already exists'}, 400)
            return

        if path == '/api/fetch':
            threading.Thread(target=fetch_all_feeds).start()
            self._send_json({'status': 'fetching'})
            return

        self.send_response(404)
        self.end_headers()

    def do_PUT(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path

        content_length = int(self.headers.get('Content-Length', 0))
        body = self.rfile.read(content_length).decode('utf-8')
        data = json.loads(body) if body else {}

        if path.startswith('/api/articles/'):
            article_id = int(path.split('/')[-1])
            conn = get_conn()
            c = conn.cursor()

            updates = []
            params = []
            if 'is_read' in data:
                updates.append('is_read = ?')
                params.append(1 if data['is_read'] else 0)
            if 'is_favorite' in data:
                updates.append('is_favorite = ?')
                params.append(1 if data['is_favorite'] else 0)

            if updates:
                params.append(article_id)
                c.execute(f'UPDATE articles SET {", ".join(updates)} WHERE id = ?', params)
                conn.commit()

            c.execute('''SELECT a.*, f.title as feed_title
                         FROM articles a JOIN feeds f ON a.feed_id = f.id
                         WHERE a.id = ?''', (article_id,))
            article = c.fetchone()
            conn.close()

            if article:
                self._send_json(dict(article))
            else:
                self._send_json({'error': 'Not found'}, 404)
            return

        if path == '/api/articles/mark_all_read':
            feed_id = data.get('feed_id')
            conn = get_conn()
            c = conn.cursor()
            if feed_id:
                c.execute('UPDATE articles SET is_read = 1 WHERE feed_id = ?', (feed_id,))
            else:
                c.execute('UPDATE articles SET is_read = 1')
            conn.commit()
            conn.close()
            self._send_json({'status': 'ok'})
            return

        self.send_response(404)
        self.end_headers()

    def do_DELETE(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path

        if path.startswith('/api/feeds/'):
            feed_id = int(path.split('/')[-1])
            conn = get_conn()
            c = conn.cursor()
            c.execute('DELETE FROM articles WHERE feed_id = ?', (feed_id,))
            c.execute('DELETE FROM feeds WHERE id = ?', (feed_id,))
            conn.commit()
            conn.close()
            self._send_json({'status': 'ok'})
            return

        self.send_response(404)
        self.end_headers()


def signal_handler(signum, frame):
    print(f"\nReceived signal {signum}, shutting down gracefully...")
    stop_event.set()


def main():
    init_db()
    print(f"Starting RSS Reader server on port {PORT}...")
    print(f"Open http://localhost:{PORT} in your browser")

    signal.signal(signal.SIGINT, signal_handler)
    signal.signal(signal.SIGTERM, signal_handler)

    worker = threading.Thread(target=background_worker, daemon=True)
    worker.start()

    server = HTTPServer(('0.0.0.0', PORT), RSSHandler)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        print("\nShutting down server...")
        stop_event.set()
        server.shutdown()
        worker.join(timeout=5)
        print("Server stopped.")


if __name__ == '__main__':
    main()
