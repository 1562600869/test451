const API_BASE = 'http://localhost:8080/api';

const state = {
    currentFilter: 'all',
    currentFeedId: 'all',
    searchQuery: '',
    feeds: [],
    articles: []
};

async function apiFetch(url, options = {}) {
    const response = await fetch(url, {
        headers: {
            'Content-Type': 'application/json',
            ...options.headers
        },
        ...options
    });
    return response.json();
}

function formatDate(timestamp) {
    if (!timestamp) return '未知时间';
    const date = new Date(timestamp * 1000);
    const now = new Date();
    const diff = now - date;
    const minutes = Math.floor(diff / 60000);
    const hours = Math.floor(diff / 3600000);
    const days = Math.floor(diff / 86400000);

    if (minutes < 1) return '刚刚';
    if (minutes < 60) return `${minutes}分钟前`;
    if (hours < 24) return `${hours}小时前`;
    if (days < 7) return `${days}天前`;
    return date.toLocaleDateString('zh-CN');
}

function escapeHtml(text) {
    const div = document.createElement('div');
    div.textContent = text;
    return div.innerHTML;
}

function stripHtml(html) {
    const div = document.createElement('div');
    div.innerHTML = html;
    return div.textContent || div.innerText || '';
}

async function loadFeeds() {
    state.feeds = await apiFetch(`${API_BASE}/feeds`);
    renderFeedsList();
    updateTotalCount();
}

async function loadArticles() {
    const params = new URLSearchParams();

    if (state.currentFeedId !== 'all') {
        params.append('feed_id', state.currentFeedId);
    }

    if (state.currentFilter === 'unread') {
        params.append('is_read', 0);
    } else if (state.currentFilter === 'read') {
        params.append('is_read', 1);
    } else if (state.currentFilter === 'favorite') {
        params.append('is_favorite', 1);
    }

    if (state.searchQuery) {
        params.append('search', state.searchQuery);
    }

    const url = `${API_BASE}/articles${params.toString() ? '?' + params.toString() : ''}`;
    state.articles = await apiFetch(url);
    renderArticles();
    updateArticlesCount();
    updateViewTitle();
}

function renderFeedsList() {
    const feedsListEl = document.getElementById('feedsList');
    const allItem = feedsListEl.querySelector('[data-feed-id="all"]');
    feedsListEl.innerHTML = '';
    if (allItem) {
        feedsListEl.appendChild(allItem);
    }

    state.feeds.forEach(feed => {
        const li = document.createElement('li');
        li.className = `feed-item ${state.currentFeedId === feed.id ? 'active' : ''}`;
        li.dataset.feedId = feed.id;

        const unreadBadge = feed.unread_count > 0
            ? `<span class="feed-count">${feed.unread_count}</span>`
            : `<span class="feed-count">${feed.article_count}</span>`;

        li.innerHTML = `
            <span class="feed-title" title="${escapeHtml(feed.title)}">${escapeHtml(feed.title)}</span>
            ${unreadBadge}
            <span class="feed-delete" data-feed-id="${feed.id}" title="删除订阅">×</span>
        `;

        li.addEventListener('click', (e) => {
            if (e.target.classList.contains('feed-delete')) {
                return;
            }
            state.currentFeedId = feed.id;
            updateFeedsActiveState();
            loadArticles();
        });

        const deleteBtn = li.querySelector('.feed-delete');
        deleteBtn.addEventListener('click', async (e) => {
            e.stopPropagation();
            if (confirm(`确定要删除订阅 "${feed.title}" 吗？相关文章也会被删除。`)) {
                await apiFetch(`${API_BASE}/feeds/${feed.id}`, { method: 'DELETE' });
                if (state.currentFeedId === feed.id) {
                    state.currentFeedId = 'all';
                }
                await loadFeeds();
                await loadArticles();
            }
        });

        feedsListEl.appendChild(li);
    });
}

function updateFeedsActiveState() {
    document.querySelectorAll('.feed-item').forEach(item => {
        item.classList.toggle('active', item.dataset.feedId == state.currentFeedId);
    });
}

function updateTotalCount() {
    const totalCountEl = document.getElementById('totalCount');
    const total = state.feeds.reduce((sum, f) => sum + f.article_count, 0);
    if (totalCountEl) {
        totalCountEl.textContent = total;
    }
}

function updateArticlesCount() {
    const countEl = document.getElementById('articlesCount');
    if (countEl) {
        countEl.textContent = `${state.articles.length} 篇`;
    }
}

function updateViewTitle() {
    const titleEl = document.getElementById('currentViewTitle');
    if (!titleEl) return;

    let title = '所有文章';
    if (state.currentFeedId !== 'all') {
        const feed = state.feeds.find(f => f.id === state.currentFeedId);
        if (feed) {
            title = feed.title;
        }
    }

    if (state.currentFilter === 'unread') {
        title += ' - 未读';
    } else if (state.currentFilter === 'read') {
        title += ' - 已读';
    } else if (state.currentFilter === 'favorite') {
        title += ' - 收藏';
    }

    if (state.searchQuery) {
        title += ` (搜索: ${state.searchQuery})`;
    }

    titleEl.textContent = title;
}

function renderArticles() {
    const listEl = document.getElementById('articlesList');
    if (!listEl) return;

    if (state.articles.length === 0) {
        listEl.innerHTML = `
            <div class="empty-state">
                <p>没有找到相关文章</p>
            </div>
        `;
        return;
    }

    listEl.innerHTML = state.articles.map(article => {
        const description = stripHtml(article.description || '').substring(0, 300);
        const isUnread = !article.is_read;
        const isFavorite = article.is_favorite;

        return `
            <div class="article-item ${isUnread ? 'unread' : 'read'}" data-article-id="${article.id}">
                <div class="article-header">
                    <a href="${escapeHtml(article.link)}" target="_blank" class="article-title" 
                       onclick="event.stopPropagation(); markAsRead(${article.id});">
                        ${escapeHtml(article.title)}
                    </a>
                    <div class="article-actions">
                        <button class="action-btn read-btn ${!isUnread ? 'active' : ''}" 
                                data-action="toggle-read" title="${isUnread ? '标记已读' : '标记未读'}"
                                onclick="event.stopPropagation(); toggleRead(${article.id}, ${!isUnread})">
                            ${isUnread ? '○' : '✓'}
                        </button>
                        <button class="action-btn ${isFavorite ? 'active' : ''}" 
                                data-action="toggle-favorite" title="${isFavorite ? '取消收藏' : '收藏'}"
                                onclick="event.stopPropagation(); toggleFavorite(${article.id}, ${!isFavorite})">
                            ${isFavorite ? '★' : '☆'}
                        </button>
                    </div>
                </div>
                <div class="article-meta">
                    <span class="article-source">${escapeHtml(article.feed_title)}</span>
                    <span>${formatDate(article.pub_date)}</span>
                </div>
                <div class="article-description">${escapeHtml(description)}${description.length >= 300 ? '...' : ''}</div>
            </div>
        `;
    }).join('');

    document.querySelectorAll('.article-item').forEach(item => {
        item.addEventListener('click', () => {
            const desc = item.querySelector('.article-description');
            if (desc) {
                desc.classList.toggle('expanded');
            }
        });
    });
}

async function markAsRead(articleId) {
    const article = state.articles.find(a => a.id === articleId);
    if (article && !article.is_read) {
        await toggleRead(articleId, true);
    }
}

async function toggleRead(articleId, isRead) {
    const updated = await apiFetch(`${API_BASE}/articles/${articleId}`, {
        method: 'PUT',
        body: JSON.stringify({ is_read: isRead })
    });

    const article = state.articles.find(a => a.id === articleId);
    if (article) {
        article.is_read = updated.is_read;
    }

    renderArticles();
    await loadFeeds();
}

async function toggleFavorite(articleId, isFavorite) {
    const updated = await apiFetch(`${API_BASE}/articles/${articleId}`, {
        method: 'PUT',
        body: JSON.stringify({ is_favorite: isFavorite })
    });

    const article = state.articles.find(a => a.id === articleId);
    if (article) {
        article.is_favorite = updated.is_favorite;
    }

    renderArticles();
}

async function addFeed(url) {
    const result = await apiFetch(`${API_BASE}/feeds`, {
        method: 'POST',
        body: JSON.stringify({ url: url })
    });

    if (result.error) {
        alert(result.error);
        return false;
    }

    return true;
}

async function markAllRead() {
    let feedId = null;
    if (state.currentFeedId !== 'all') {
        feedId = state.currentFeedId;
    }

    await apiFetch(`${API_BASE}/articles/mark_all_read`, {
        method: 'PUT',
        body: JSON.stringify({ feed_id: feedId })
    });

    await loadArticles();
    await loadFeeds();
}

async function refreshFeeds() {
    const btn = document.getElementById('refreshBtn');
    if (btn) {
        const originalText = btn.textContent;
        btn.textContent = '刷新中...';
        btn.disabled = true;

        await apiFetch(`${API_BASE}/fetch`, { method: 'POST' });

        setTimeout(async () => {
            await loadFeeds();
            await loadArticles();
            btn.textContent = originalText;
            btn.disabled = false;
        }, 2000);
    }
}

function debounce(func, wait) {
    let timeout;
    return function executedFunction(...args) {
        const later = () => {
            clearTimeout(timeout);
            func(...args);
        };
        clearTimeout(timeout);
        timeout = setTimeout(later, wait);
    };
}

function init() {
    const addFeedForm = document.getElementById('addFeedForm');
    if (addFeedForm) {
        addFeedForm.addEventListener('submit', async (e) => {
            e.preventDefault();
            const input = document.getElementById('feedUrl');
            const url = input.value.trim();
            if (url) {
                const success = await addFeed(url);
                if (success) {
                    input.value = '';
                    await loadFeeds();
                    setTimeout(() => loadArticles(), 2000);
                }
            }
        });
    }

    document.querySelectorAll('.filter-btn').forEach(btn => {
        btn.addEventListener('click', () => {
            document.querySelectorAll('.filter-btn').forEach(b => b.classList.remove('active'));
            btn.classList.add('active');
            state.currentFilter = btn.dataset.filter;
            loadArticles();
        });
    });

    const allItem = document.querySelector('[data-feed-id="all"]');
    if (allItem) {
        allItem.addEventListener('click', (e) => {
            if (e.target.classList.contains('feed-delete')) return;
            state.currentFeedId = 'all';
            updateFeedsActiveState();
            loadArticles();
        });
    }

    const searchInput = document.getElementById('searchInput');
    if (searchInput) {
        const debouncedSearch = debounce(() => {
            state.searchQuery = searchInput.value.trim();
            loadArticles();
        }, 300);
        searchInput.addEventListener('input', debouncedSearch);
    }

    const refreshBtn = document.getElementById('refreshBtn');
    if (refreshBtn) {
        refreshBtn.addEventListener('click', refreshFeeds);
    }

    const markAllReadBtn = document.getElementById('markAllReadBtn');
    if (markAllReadBtn) {
        markAllReadBtn.addEventListener('click', () => {
            if (confirm('确定要将所有文章标记为已读吗？')) {
                markAllRead();
            }
        });
    }

    loadFeeds();
    loadArticles();
}

document.addEventListener('DOMContentLoaded', init);
