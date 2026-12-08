(function () {
    function escapeHtml(value) {
        const div = document.createElement('div');
        div.textContent = value == null ? '' : String(value);
        return div.innerHTML;
    }

    function getCsrfToken() {
        const meta = document.querySelector('meta[name="csrf-token"]');
        if (meta && meta.getAttribute('content')) {
            return meta.getAttribute('content');
        }
        const input = document.querySelector('input[name="csrfmiddlewaretoken"]');
        return input ? input.value : '';
    }

    document.addEventListener('DOMContentLoaded', function () {
        const navRoot = document.getElementById('edlNotificationCenter');
        if (!navRoot) {
            return;
        }

        const feedUrl = navRoot.getAttribute('data-feed-url');
        const readAllUrl = navRoot.getAttribute('data-read-all-url');
        let popupAckUrl = navRoot.getAttribute('data-popup-ack-url');
        const prefUrl = navRoot.getAttribute('data-pref-url');

        const unreadBadge = document.getElementById('edlNotifUnreadBadge');
        const feedList = document.getElementById('edlNotifFeedList');
        const markAllBtn = document.getElementById('edlNotifMarkAllRead');
        const soundToggleBtn = document.getElementById('edlNotifSoundToggle');
        const audioUnlockNotice = document.getElementById('edlAudioAutoplayNotice');
        const toastContainer = document.getElementById('edlAlertToastContainer');

        let soundEnabled = true;
        let audioCtx = null;
        const POPUP_AUTO_DISMISS_MS = 8000;
        const shownPopupMemory = new Set();
        const pendingDeliveryAckIds = new Set();

        function getPopupStorage() {
            try {
                const raw = sessionStorage.getItem('edl_shown_popup_keys');
                return new Set(raw ? JSON.parse(raw) : []);
            } catch (e) {
                return new Set();
            }
        }

        function markPopupShown(item) {
            const notifKey = String(item.notification_id);
            const eventKey = `${item.alert_id}:${item.notification_type}`;
            shownPopupMemory.add(notifKey);
            shownPopupMemory.add(eventKey);
            try {
                const set = getPopupStorage();
                set.add(notifKey);
                set.add(eventKey);
                const trimmed = Array.from(set).slice(-120);
                sessionStorage.setItem('edl_shown_popup_keys', JSON.stringify(trimmed));
            } catch (e) {
                // Ignore storage quota errors
            }
        }

        function hasPopupBeenShown(item) {
            const notifKey = String(item.notification_id);
            const eventKey = `${item.alert_id}:${item.notification_type}`;
            if (shownPopupMemory.has(notifKey) || shownPopupMemory.has(eventKey)) {
                return true;
            }
            const stored = getPopupStorage();
            return stored.has(notifKey) || stored.has(eventKey);
        }

        function getPlayedStorage() {
            try {
                const raw = sessionStorage.getItem('edl_played_notif_ids');
                return new Set(raw ? JSON.parse(raw) : []);
            } catch (e) {
                return new Set();
            }
        }

        function markPlayedStorage(notifId) {
            try {
                const set = getPlayedStorage();
                set.add(String(notifId));
                const trimmed = Array.from(set).slice(-100);
                sessionStorage.setItem('edl_played_notif_ids', JSON.stringify(trimmed));
            } catch (e) {
                // Ignore storage quota errors
            }
        }

        function ensureAudioContext() {
            const AudioCtx = window.AudioContext || window.webkitAudioContext;
            if (!AudioCtx) {
                return null;
            }
            if (!audioCtx) {
                audioCtx = new AudioCtx();
            }
            if (audioCtx.state === 'suspended') {
                audioCtx.resume().catch(function () {});
            }
            return audioCtx;
        }

        function unlockAudioOnGesture() {
            const ctx = ensureAudioContext();
            if (ctx && ctx.state === 'running' && audioUnlockNotice) {
                audioUnlockNotice.classList.add('d-none');
            }
        }

        document.addEventListener('pointerdown', unlockAudioOnGesture, { once: false });
        document.addEventListener('keydown', unlockAudioOnGesture, { once: false });

        function playToneSequence(notes) {
            if (!soundEnabled) {
                return;
            }
            const ctx = ensureAudioContext();
            if (!ctx) {
                return;
            }
            if (ctx.state === 'suspended') {
                if (audioUnlockNotice) {
                    audioUnlockNotice.classList.remove('d-none');
                }
                return;
            }
            if (audioUnlockNotice) {
                audioUnlockNotice.classList.add('d-none');
            }

            let offset = ctx.currentTime + 0.02;
            notes.forEach(function (note) {
                const osc = ctx.createOscillator();
                const gain = ctx.createGain();
                osc.type = note.type || 'sine';
                osc.frequency.setValueAtTime(note.freq, offset);
                gain.gain.setValueAtTime(0.001, offset);
                gain.gain.exponentialRampToValueAtTime(0.14, offset + 0.02);
                gain.gain.exponentialRampToValueAtTime(0.001, offset + note.duration);
                osc.connect(gain);
                gain.connect(ctx.destination);
                osc.start(offset);
                osc.stop(offset + note.duration + 0.01);
                offset += note.duration + 0.04;
            });
        }

        function playSoundForNotification(item) {
            if (!soundEnabled) {
                return;
            }
            const played = getPlayedStorage();
            if (played.has(String(item.notification_id))) {
                return;
            }
            markPlayedStorage(item.notification_id);

            if (item.tone === 'recovery') {
                // Pleasant ascending recovery chime
                playToneSequence([
                    { freq: 523.25, duration: 0.12, type: 'triangle' },
                    { freq: 659.25, duration: 0.12, type: 'triangle' },
                    { freq: 783.99, duration: 0.22, type: 'triangle' }
                ]);
            } else if (item.tone === 'critical') {
                // Urgent two-tone critical alert chime
                playToneSequence([
                    { freq: 880, duration: 0.14, type: 'sine' },
                    { freq: 660, duration: 0.14, type: 'sine' },
                    { freq: 880, duration: 0.18, type: 'sine' }
                ]);
            }
        }

        function updateSoundButtonUI() {
            if (!soundToggleBtn) {
                return;
            }
            soundToggleBtn.textContent = soundEnabled ? 'Sound: On' : 'Sound: Off';
            soundToggleBtn.classList.toggle('btn-outline-primary', soundEnabled);
            soundToggleBtn.classList.toggle('btn-outline-secondary', !soundEnabled);
            soundToggleBtn.setAttribute('aria-pressed', soundEnabled ? 'true' : 'false');
        }

        function updateUnreadBadge(count) {
            if (!unreadBadge) {
                return;
            }
            unreadBadge.textContent = count > 99 ? '99+' : String(count);
            unreadBadge.classList.toggle('d-none', count <= 0);
        }

        function renderNotificationCenter(items) {
            if (!feedList) {
                return;
            }
            if (!items || items.length === 0) {
                feedList.innerHTML = '<div class="px-3 py-4 text-center text-secondary small">No recent network alerts.</div>';
                return;
            }

            feedList.innerHTML = items.map(function (item) {
                const badgeClass = item.tone === 'recovery'
                    ? 'text-bg-success'
                    : (item.tone === 'critical' ? 'text-bg-danger' : 'text-bg-warning');
                const badgeLabel = item.connectivity_label || (item.tone === 'recovery' ? 'Connected' : 'Disconnected');
                const unreadClass = item.is_read ? '' : 'edl-notif-item--unread';
                const circuitBadge = item.circuit_id
                    ? `<span class="text-muted"> &middot; ${escapeHtml(item.circuit_id)}</span>`
                    : '';
                const siteLine = item.has_site_mapping
                    ? `${escapeHtml(item.division)} &middot; ${escapeHtml(item.area_office)} &middot; ${escapeHtml(item.site_name)}`
                    : 'Unmapped Router Host';
                const timeLine = item.tone === 'recovery' && item.resolved_at
                    ? `Recovered ${escapeHtml(item.resolved_at)} (Downtime: ${escapeHtml(item.downtime_display)})`
                    : `Detected ${escapeHtml(item.detected_at)}`;

                return `
                    <div class="edl-notif-item ${unreadClass} px-3 py-2 border-bottom">
                        <div class="d-flex justify-content-between align-items-center gap-2 mb-1">
                            <span class="badge ${badgeClass}">${escapeHtml(badgeLabel)}</span>
                            <span class="small text-secondary">${escapeHtml(item.status)}</span>
                        </div>
                        <a
                            href="${escapeHtml(item.detail_url)}"
                            class="d-block fw-semibold text-dark text-decoration-none small"
                            data-mark-read-url="${escapeHtml(item.read_url)}"
                        >
                            ${escapeHtml(item.device_name)}${circuitBadge} (<code>${escapeHtml(item.ip_address)}</code>)
                        </a>
                        <div class="small text-secondary text-truncate">${escapeHtml(item.problem_description)}</div>
                        <div class="small text-muted">${siteLine} &middot; Severity: ${escapeHtml(item.severity)}</div>
                        <div class="small text-muted mt-1">${timeLine}</div>
                    </div>
                `;
            }).join('');
        }

        function dismissToastElement(toastEl) {
            if (!toastEl || toastEl.dataset.dismissed === '1') {
                return;
            }
            toastEl.dataset.dismissed = '1';
            const timerId = Number(toastEl.dataset.dismissTimerId || '0');
            if (timerId) {
                window.clearTimeout(timerId);
            }
            toastEl.classList.add('edl-alert-toast--hiding');
            window.setTimeout(function () {
                if (toastEl.parentNode) {
                    toastEl.remove();
                }
            }, 220);
        }

        function showToastPopup(item) {
            if (!toastContainer) {
                return false;
            }
            if (hasPopupBeenShown(item)) {
                return true;
            }

            const toneClass = item.tone === 'recovery'
                ? 'edl-alert-toast--recovery'
                : (item.tone === 'critical' ? 'edl-alert-toast--critical' : 'edl-alert-toast--warning');
            const badgeClass = item.tone === 'recovery'
                ? 'text-bg-success'
                : (item.tone === 'critical' ? 'text-bg-danger' : 'text-bg-warning');
            const badgeLabel = item.connectivity_label || (item.tone === 'recovery' ? 'Connected' : 'Disconnected');
            const titleText = item.tone === 'recovery'
                ? 'Router Connectivity Recovered'
                : 'Router Disconnected';

            const circuitLine = item.circuit_id
                ? `<div><strong>Circuit ID:</strong> ${escapeHtml(item.circuit_id)}</div>`
                : '';

            const recoveryLines = item.tone === 'recovery'
                ? `<div><strong>Recovered:</strong> ${escapeHtml(item.resolved_at || '—')} &middot; <strong>Downtime:</strong> ${escapeHtml(item.downtime_display)}</div>`
                : '';

            const ackBtnHtml = item.can_acknowledge
                ? `<button type="button" class="btn btn-outline-dark btn-sm" data-toast-ack="${escapeHtml(item.acknowledge_url)}">Acknowledge</button>`
                : '';

            try {
                const toastEl = document.createElement('div');
                toastEl.className = `edl-alert-toast ${toneClass} p-3 mb-2 shadow-lg`;
                toastEl.setAttribute('role', 'alert');
                toastEl.dataset.notificationId = String(item.notification_id);
                toastEl.innerHTML = `
                    <div class="d-flex justify-content-between align-items-start gap-2 mb-2">
                        <div class="d-flex align-items-center gap-2">
                            <span class="badge ${badgeClass}">${escapeHtml(badgeLabel)}</span>
                            <strong class="small text-dark">${escapeHtml(titleText)}</strong>
                        </div>
                        <button type="button" class="btn-close btn-sm" aria-label="Dismiss" data-toast-dismiss></button>
                    </div>
                    <div class="small text-dark mb-2">
                        <div><strong>Router:</strong> ${escapeHtml(item.device_name)}</div>
                        ${circuitLine}
                        <div><strong>Router IP:</strong> <code>${escapeHtml(item.ip_address)}</code></div>
                        <div><strong>Division:</strong> ${escapeHtml(item.division)} &middot; <strong>Area Office:</strong> ${escapeHtml(item.area_office)}</div>
                        <div><strong>District / Site:</strong> ${escapeHtml(item.district)} / ${escapeHtml(item.site_name)}</div>
                        <div><strong>Problem:</strong> ${escapeHtml(item.problem_description)}</div>
                        <div><strong>Severity:</strong> ${escapeHtml(item.severity)} &middot; <strong>Status:</strong> ${escapeHtml(item.status)}</div>
                        <div><strong>Detected:</strong> ${escapeHtml(item.detected_at)}</div>
                        ${recoveryLines}
                    </div>
                    <div class="d-flex flex-wrap gap-2">
                        ${ackBtnHtml}
                        <a href="${escapeHtml(item.detail_url)}" class="btn btn-primary btn-sm text-white" data-mark-read-url="${escapeHtml(item.read_url)}">
                            View Alert
                        </a>
                    </div>
                `;

                toastContainer.appendChild(toastEl);
                if (!toastEl.isConnected) {
                    return false;
                }
                markPopupShown(item);
                const timerId = window.setTimeout(function () {
                    dismissToastElement(toastEl);
                }, POPUP_AUTO_DISMISS_MS);
                toastEl.dataset.dismissTimerId = String(timerId);
                playSoundForNotification(item);
                return true;
            } catch (e) {
                return false;
            }
        }

        function flushPopupDeliveries() {
            if (!popupAckUrl || pendingDeliveryAckIds.size === 0) {
                return;
            }
            const batchIds = Array.from(pendingDeliveryAckIds);
            fetch(popupAckUrl, {
                method: 'POST',
                headers: {
                    'Content-Type': 'application/json',
                    'X-CSRFToken': getCsrfToken(),
                    'Accept': 'application/json'
                },
                body: JSON.stringify({ notification_ids: batchIds }),
                keepalive: true
            })
                .then(function (resp) {
                    if (!resp.ok) {
                        throw new Error('Popup delivery ack failed');
                    }
                    return resp.json();
                })
                .then(function (ackData) {
                    if (ackData && ackData.ok) {
                        batchIds.forEach(function (id) {
                            pendingDeliveryAckIds.delete(id);
                        });
                    }
                })
                .catch(function () {
                    // Retain pendingDeliveryAckIds and retry on next poll
                });
        }

        function pollNotifications(triggerSync) {
            const url = triggerSync ? `${feedUrl}?poll=1` : feedUrl;
            fetch(url, { headers: { 'Accept': 'application/json' } })
                .then(function (resp) {
                    if (!resp.ok) {
                        throw new Error('Notification poll failed');
                    }
                    return resp.json();
                })
                .then(function (data) {
                    if (data.popup_ack_url) {
                        popupAckUrl = data.popup_ack_url;
                    }
                    soundEnabled = Boolean(data.sound_enabled);
                    updateSoundButtonUI();
                    updateUnreadBadge(data.unread_count || 0);
                    renderNotificationCenter(data.recent || []);

                    if (Array.isArray(data.new_popups)) {
                        data.new_popups.forEach(function (popupItem) {
                            if (showToastPopup(popupItem) && popupItem.notification_id != null) {
                                pendingDeliveryAckIds.add(popupItem.notification_id);
                            }
                        });
                    }
                    flushPopupDeliveries();
                })
                .catch(function () {
                    // Fail silently without crashing UI; server keeps popup_delivered=False for retry
                });
        }

        if (markAllBtn && readAllUrl) {
            markAllBtn.addEventListener('click', function () {
                fetch(readAllUrl, {
                    method: 'POST',
                    headers: {
                        'X-CSRFToken': getCsrfToken(),
                        'Accept': 'application/json'
                    }
                })
                    .then(function (r) { return r.json(); })
                    .then(function (data) {
                        updateUnreadBadge(data.unread_count || 0);
                        pollNotifications(false);
                    })
                    .catch(function () {});
            });
        }

        if (soundToggleBtn && prefUrl) {
            soundToggleBtn.addEventListener('click', function () {
                unlockAudioOnGesture();
                const nextState = !soundEnabled;
                fetch(prefUrl, {
                    method: 'POST',
                    headers: {
                        'Content-Type': 'application/json',
                        'X-CSRFToken': getCsrfToken(),
                        'Accept': 'application/json'
                    },
                    body: JSON.stringify({ sound_enabled: nextState })
                })
                    .then(function (r) { return r.json(); })
                    .then(function (data) {
                        soundEnabled = Boolean(data.sound_enabled);
                        updateSoundButtonUI();
                        if (soundEnabled) {
                            playToneSequence([{ freq: 659.25, duration: 0.1, type: 'triangle' }]);
                        }
                    })
                    .catch(function () {});
            });
        }

        if (audioUnlockNotice) {
            audioUnlockNotice.addEventListener('click', function () {
                unlockAudioOnGesture();
                if (soundEnabled) {
                    playToneSequence([{ freq: 659.25, duration: 0.1, type: 'triangle' }]);
                }
            });
        }

        if (feedList) {
            feedList.addEventListener('click', function (e) {
                const link = e.target.closest('[data-mark-read-url]');
                if (!link) {
                    return;
                }
                const readUrl = link.getAttribute('data-mark-read-url');
                if (readUrl) {
                    fetch(readUrl, {
                        method: 'POST',
                        headers: { 'X-CSRFToken': getCsrfToken() },
                        keepalive: true
                    }).catch(function () {});
                }
            });
        }

        if (toastContainer) {
            toastContainer.addEventListener('click', function (e) {
                const dismissBtn = e.target.closest('[data-toast-dismiss]');
                if (dismissBtn) {
                    const toast = dismissBtn.closest('.edl-alert-toast');
                    if (toast) dismissToastElement(toast);
                    return;
                }

                const ackBtn = e.target.closest('[data-toast-ack]');
                if (ackBtn) {
                    const ackUrl = ackBtn.getAttribute('data-toast-ack');
                    ackBtn.disabled = true;
                    ackBtn.textContent = 'Acknowledging...';
                    fetch(ackUrl, {
                        method: 'POST',
                        headers: {
                            'X-CSRFToken': getCsrfToken(),
                            'Accept': 'application/json',
                            'X-Requested-With': 'XMLHttpRequest'
                        }
                    })
                        .then(function (r) { return r.json(); })
                        .then(function (data) {
                            if (data.ok) {
                                ackBtn.textContent = `Acknowledged (${data.acknowledged_by})`;
                                ackBtn.classList.remove('btn-outline-dark');
                                ackBtn.classList.add('btn-success');
                                pollNotifications(false);
                            } else {
                                ackBtn.disabled = false;
                                ackBtn.textContent = 'Acknowledge';
                            }
                        })
                        .catch(function () {
                            ackBtn.disabled = false;
                            ackBtn.textContent = 'Acknowledge';
                        });
                    return;
                }

                const readLink = e.target.closest('[data-mark-read-url]');
                if (readLink) {
                    const readUrl = readLink.getAttribute('data-mark-read-url');
                    if (readUrl) {
                        fetch(readUrl, {
                            method: 'POST',
                            headers: { 'X-CSRFToken': getCsrfToken() },
                            keepalive: true
                        }).catch(function () {});
                    }
                }
            });
        }

        // Initial fetch (with cooldown-protected Zabbix check) and periodic polling every 20s
        pollNotifications(true);
        setInterval(function () {
            pollNotifications(true);
        }, 20000);
    });
})();
