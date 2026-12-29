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

        const bellBtn = navRoot.querySelector('[data-bs-toggle="dropdown"]');
        const unreadBadge = document.getElementById('edlNotifUnreadBadge');
        const errorDot = document.getElementById('edlNotifErrorDot');
        const syncStatusNotice = document.getElementById('edlSyncStatusNotice');
        const feedList = document.getElementById('edlNotifFeedList');
        const markAllBtn = document.getElementById('edlNotifMarkAllRead');
        const soundToggleBtn = document.getElementById('edlNotifSoundToggle');
        const audioUnlockNotice = document.getElementById('edlAudioAutoplayNotice');
        const toastContainer = document.getElementById('edlAlertToastContainer');

        const MAX_VISIBLE_POPUPS = 4;
        const RECOVERY_AUTO_DISMISS_MS = 12000;
        const RECOVERY_DWELL_ACK_MS = 3000;
        const DEFAULT_POLL_COOLDOWN_SEC = 30;
        const ERROR_STATUS_CODES = new Set(['CONFIG_ERROR', 'AUTH_ERROR', 'UNAVAILABLE', 'API_ERROR']);

        let soundEnabled = true;
        let audioCtx = null;
        let pollCooldownSeconds = DEFAULT_POLL_COOLDOWN_SEC;
        let pollTimerId = null;
        let slotRefillTimerId = null;
        let isPollingInFlight = false;
        let queuedManualPollSync = null;
        let lastPollStartedAt = 0;
        let consecutiveFetchFailures = 0;
        let lastPendingPopupTotal = 0;
        let lastSyncErrorKey = '';

        // In-memory only: prevents duplicating an already-mounted toast during 20s-31s polling
        // without suppressing unacknowledged alerts across page navigations or refreshes.
        const activeRenderedIds = new Set();
        const playedSoundIds = new Set();
        const pendingDeliveryAckIds = new Set();
        const recoveryTimers = new Map();

        function getActiveToastElements() {
            if (!toastContainer) {
                return [];
            }
            return Array.from(toastContainer.querySelectorAll('.edl-alert-toast[data-notification-id]'));
        }

        function getActivePopupIds() {
            return getActiveToastElements()
                .map(function (el) { return el.dataset.notificationId; })
                .filter(Boolean);
        }

        function isToastMounted(notificationId) {
            if (!toastContainer || notificationId == null) {
                return false;
            }
            const idStr = String(notificationId);
            if (activeRenderedIds.has(idStr)) {
                return true;
            }
            return getActiveToastElements().some(function (el) {
                return el.dataset.notificationId === idStr;
            });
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
            if (!soundEnabled || item.notification_id == null) {
                return;
            }
            const key = String(item.notification_id);
            if (playedSoundIds.has(key)) {
                return;
            }
            playedSoundIds.add(key);

            if (item.tone === 'recovery') {
                playToneSequence([
                    { freq: 523.25, duration: 0.12, type: 'triangle' },
                    { freq: 659.25, duration: 0.12, type: 'triangle' },
                    { freq: 783.99, duration: 0.22, type: 'triangle' }
                ]);
            } else if (item.tone === 'critical') {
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

        function setSyncErrorBanner(titleText, detailText, isWarning) {
            if (errorDot) {
                errorDot.classList.toggle('d-none', !isWarning);
            }
            if (bellBtn) {
                bellBtn.classList.toggle('border-warning', Boolean(isWarning));
            }
            if (!syncStatusNotice) {
                return;
            }
            if (!isWarning) {
                syncStatusNotice.classList.add('d-none');
                syncStatusNotice.textContent = '';
                lastSyncErrorKey = '';
                return;
            }
            const errKey = `${titleText}|${detailText}`;
            if (errKey !== lastSyncErrorKey) {
                lastSyncErrorKey = errKey;
                syncStatusNotice.innerHTML = `<strong>${escapeHtml(titleText)}:</strong> ${escapeHtml(detailText)}`;
            }
            syncStatusNotice.classList.remove('d-none');
        }

        function updateOverflowIndicator(pendingTotal) {
            if (!toastContainer) {
                return;
            }
            const existingBanner = document.getElementById('edlAlertOverflowBanner');
            const activeCount = getActiveToastElements().length;
            const overflowCount = Math.max(0, Number(pendingTotal || 0) - activeCount);

            if (overflowCount <= 0) {
                if (existingBanner) {
                    existingBanner.remove();
                }
                return;
            }

            const historyUrl = navRoot.getAttribute('data-history-url') || '/monitor/alerts/';
            const labelText = overflowCount === 1
                ? '+1 more pending alert'
                : `+${overflowCount} more pending alerts`;

            let banner = existingBanner;
            if (!banner) {
                banner = document.createElement('div');
                banner.id = 'edlAlertOverflowBanner';
                banner.className = 'edl-alert-overflow-banner p-2 px-3 mb-2 shadow-sm d-flex align-items-center justify-content-between gap-2';
                banner.setAttribute('role', 'status');
            }
            banner.innerHTML = `
                <span class="small fw-semibold text-dark">${escapeHtml(labelText)}</span>
                <a href="${escapeHtml(historyUrl)}" class="btn btn-outline-primary btn-sm py-0 px-2">View Queue</a>
            `;
            toastContainer.appendChild(banner);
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

        function queuePopupDeliveryAck(notificationId) {
            if (notificationId == null || notificationId === '') {
                return Promise.resolve();
            }
            pendingDeliveryAckIds.add(String(notificationId));
            return flushPopupDeliveries();
        }

        function clearRecoveryTracking(notifId) {
            const state = recoveryTimers.get(String(notifId));
            if (!state) {
                return;
            }
            if (state.dismissTimerId) {
                window.clearTimeout(state.dismissTimerId);
            }
            if (state.dwellTimerId) {
                window.clearTimeout(state.dwellTimerId);
            }
            recoveryTimers.delete(String(notifId));
        }

        function scheduleSlotRefill(waitPromise) {
            if (slotRefillTimerId) {
                window.clearTimeout(slotRefillTimerId);
            }
            const runRefill = function () {
                slotRefillTimerId = window.setTimeout(function () {
                    slotRefillTimerId = null;
                    if (getActiveToastElements().length < MAX_VISIBLE_POPUPS && lastPendingPopupTotal > 0) {
                        pollNotifications(false);
                    }
                }, 120);
            };
            if (waitPromise && typeof waitPromise.finally === 'function') {
                waitPromise.finally(runRefill);
            } else {
                runRefill();
            }
        }

        function dismissToastElement(toastEl, confirmDelivery) {
            if (!toastEl || toastEl.dataset.dismissed === '1') {
                return;
            }
            toastEl.dataset.dismissed = '1';
            const notifId = toastEl.dataset.notificationId;
            clearRecoveryTracking(notifId);

            let ackPromise = null;
            if (confirmDelivery && notifId) {
                ackPromise = queuePopupDeliveryAck(notifId);
            }

            toastEl.classList.add('edl-alert-toast--hiding');
            window.setTimeout(function () {
                if (toastEl.parentNode) {
                    toastEl.remove();
                }
                if (notifId && !confirmDelivery) {
                    activeRenderedIds.delete(String(notifId));
                }
                updateOverflowIndicator(lastPendingPopupTotal);
                scheduleSlotRefill(ackPromise);
            }, 220);
        }

        function startRecoveryTimers(toastEl, notifId) {
            const key = String(notifId);
            const state = {
                toastEl: toastEl,
                dismissRemainingMs: RECOVERY_AUTO_DISMISS_MS,
                dwellRemainingMs: RECOVERY_DWELL_ACK_MS,
                dwellConfirmed: false,
                startedAt: 0,
                dismissTimerId: null,
                dwellTimerId: null
            };
            recoveryTimers.set(key, state);

            function runTimers() {
                if (document.hidden || toastEl.dataset.dismissed === '1' || !toastEl.isConnected) {
                    return;
                }
                state.startedAt = Date.now();
                if (!state.dwellConfirmed) {
                    state.dwellTimerId = window.setTimeout(function () {
                        state.dwellConfirmed = true;
                        state.dwellRemainingMs = 0;
                        if (!document.hidden && toastEl.isConnected && toastEl.dataset.dismissed !== '1') {
                            queuePopupDeliveryAck(key);
                        }
                    }, Math.max(0, state.dwellRemainingMs));
                }
                state.dismissTimerId = window.setTimeout(function () {
                    dismissToastElement(toastEl, true);
                }, Math.max(0, state.dismissRemainingMs));
            }

            state.pause = function () {
                if (!state.startedAt) {
                    return;
                }
                const elapsed = Math.max(0, Date.now() - state.startedAt);
                state.startedAt = 0;
                if (state.dismissTimerId) {
                    window.clearTimeout(state.dismissTimerId);
                    state.dismissTimerId = null;
                }
                if (state.dwellTimerId) {
                    window.clearTimeout(state.dwellTimerId);
                    state.dwellTimerId = null;
                }
                state.dismissRemainingMs = Math.max(0, state.dismissRemainingMs - elapsed);
                state.dwellRemainingMs = Math.max(0, state.dwellRemainingMs - elapsed);
            };

            state.resume = function () {
                if (!state.startedAt) {
                    runTimers();
                }
            };

            runTimers();
        }

        function showToastPopup(item) {
            if (!toastContainer || item.notification_id == null) {
                return false;
            }
            const idStr = String(item.notification_id);
            if (isToastMounted(idStr)) {
                return false;
            }
            if (getActiveToastElements().length >= MAX_VISIBLE_POPUPS) {
                return false;
            }

            const isRecovery = item.notification_type === 'RECOVERY' || item.tone === 'recovery';
            const toneClass = isRecovery
                ? 'edl-alert-toast--recovery'
                : (item.tone === 'critical' ? 'edl-alert-toast--critical' : 'edl-alert-toast--warning');
            const badgeClass = isRecovery
                ? 'text-bg-success'
                : (item.tone === 'critical' ? 'text-bg-danger' : 'text-bg-warning');
            const badgeLabel = item.connectivity_label || (isRecovery ? 'Connected' : 'Disconnected');
            const titleText = isRecovery
                ? 'Router Connectivity Recovered'
                : 'Router Disconnected';

            const circuitLine = item.circuit_id
                ? `<div><strong>Circuit ID:</strong> ${escapeHtml(item.circuit_id)}</div>`
                : '';

            const recoveryLines = isRecovery
                ? `<div><strong>Recovered:</strong> ${escapeHtml(item.resolved_at || '—')} &middot; <strong>Downtime:</strong> ${escapeHtml(item.downtime_display)}</div>`
                : '';

            const ackBtnHtml = item.can_acknowledge
                ? `<button type="button" class="btn btn-outline-dark btn-sm" data-toast-ack="${escapeHtml(item.acknowledge_url)}">Acknowledge</button>`
                : '';

            const pinHintHtml = !isRecovery
                ? `<span class="badge text-bg-light border text-secondary ms-auto">Stays until dismissed</span>`
                : '';

            try {
                const toastEl = document.createElement('div');
                toastEl.className = `edl-alert-toast ${toneClass} p-3 mb-2 shadow-lg`;
                toastEl.setAttribute('role', 'alert');
                toastEl.dataset.notificationId = idStr;
                toastEl.dataset.notificationType = item.notification_type || (isRecovery ? 'RECOVERY' : 'PROBLEM');
                toastEl.innerHTML = `
                    <div class="d-flex justify-content-between align-items-start gap-2 mb-2">
                        <div class="d-flex flex-wrap align-items-center gap-2">
                            <span class="badge ${badgeClass}">${escapeHtml(badgeLabel)}</span>
                            <strong class="small text-dark">${escapeHtml(titleText)}</strong>
                        </div>
                        <button type="button" class="btn-close btn-sm" aria-label="Dismiss alert notification" data-toast-dismiss></button>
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
                    <div class="d-flex flex-wrap align-items-center gap-2">
                        ${ackBtnHtml}
                        <a href="${escapeHtml(item.detail_url)}" class="btn btn-primary btn-sm text-white" data-mark-read-url="${escapeHtml(item.read_url)}">
                            View Alert
                        </a>
                        ${pinHintHtml}
                    </div>
                `;

                const overflowBanner = document.getElementById('edlAlertOverflowBanner');
                if (overflowBanner) {
                    toastContainer.insertBefore(toastEl, overflowBanner);
                } else {
                    toastContainer.appendChild(toastEl);
                }

                if (!toastEl.isConnected) {
                    return false;
                }

                activeRenderedIds.add(idStr);
                playSoundForNotification(item);

                if (isRecovery) {
                    // Only RECOVERY popups auto-dismiss; PROBLEM/DISCONNECTED stay pinned until manual action.
                    startRecoveryTimers(toastEl, idStr);
                }
                return true;
            } catch (e) {
                return false;
            }
        }

        function flushPopupDeliveries() {
            if (!popupAckUrl || pendingDeliveryAckIds.size === 0) {
                return Promise.resolve();
            }
            const batchIds = Array.from(pendingDeliveryAckIds);
            return fetch(popupAckUrl, {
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
                            if (!getActivePopupIds().includes(String(id))) {
                                activeRenderedIds.delete(String(id));
                            }
                        });
                    }
                })
                .catch(function () {
                    // Retain pendingDeliveryAckIds and retry cleanly on next cycle
                });
        }

        function scheduleNextPoll() {
            if (pollTimerId) {
                window.clearTimeout(pollTimerId);
            }
            const safeCooldownSec = Math.max(15, Number(pollCooldownSeconds) || DEFAULT_POLL_COOLDOWN_SEC);
            const intervalMs = (safeCooldownSec + 1) * 1000;
            pollTimerId = window.setTimeout(function () {
                pollNotifications(true);
            }, intervalMs);
        }

        function buildFeedUrl(triggerSync) {
            const params = new URLSearchParams();
            if (triggerSync) {
                params.set('poll', '1');
            }
            const activeIds = getActivePopupIds();
            if (activeIds.length > 0) {
                params.set('active_ids', activeIds.join(','));
            }
            const qs = params.toString();
            if (!qs) {
                return feedUrl;
            }
            return `${feedUrl}${feedUrl.indexOf('?') === -1 ? '?' : '&'}${qs}`;
        }

        function pollNotifications(triggerSync) {
            if (!feedUrl) {
                return;
            }
            if (isPollingInFlight) {
                queuedManualPollSync = queuedManualPollSync === true || Boolean(triggerSync);
                return;
            }
            isPollingInFlight = true;
            lastPollStartedAt = Date.now();

            fetch(buildFeedUrl(Boolean(triggerSync)), { headers: { 'Accept': 'application/json' } })
                .then(function (resp) {
                    if (!resp.ok) {
                        throw new Error('Notification poll failed (' + resp.status + ')');
                    }
                    return resp.json();
                })
                .then(function (data) {
                    consecutiveFetchFailures = 0;

                    if (data.popup_ack_url) {
                        popupAckUrl = data.popup_ack_url;
                    }
                    if (data.poll_interval_seconds) {
                        pollCooldownSeconds = Number(data.poll_interval_seconds) || DEFAULT_POLL_COOLDOWN_SEC;
                    }

                    soundEnabled = Boolean(data.sound_enabled);
                    updateSoundButtonUI();
                    updateUnreadBadge(data.unread_count || 0);
                    renderNotificationCenter(data.recent || []);

                    if (ERROR_STATUS_CODES.has(data.server_status_code)) {
                        setSyncErrorBanner(
                            `Zabbix Sync (${data.server_status || data.server_status_code})`,
                            data.sync_error_message || 'Monitoring synchronization reported an issue.',
                            true
                        );
                    } else {
                        setSyncErrorBanner('', '', false);
                    }

                    if (Array.isArray(data.new_popups)) {
                        data.new_popups.forEach(function (popupItem) {
                            showToastPopup(popupItem);
                        });
                    }

                    lastPendingPopupTotal = Number(
                        data.pending_popup_count != null
                            ? data.pending_popup_count
                            : ((data.new_popups || []).length)
                    );
                    updateOverflowIndicator(lastPendingPopupTotal);
                    flushPopupDeliveries();
                })
                .catch(function () {
                    consecutiveFetchFailures += 1;
                    if (consecutiveFetchFailures >= 2) {
                        setSyncErrorBanner(
                            'Notification Polling Issue',
                            'Unable to reach portal notification feed. Retrying automatically.',
                            true
                        );
                    }
                })
                .finally(function () {
                    isPollingInFlight = false;
                    scheduleNextPoll();
                    if (queuedManualPollSync !== null) {
                        const nextSync = queuedManualPollSync;
                        queuedManualPollSync = null;
                        pollNotifications(nextSync);
                    }
                });
        }

        document.addEventListener('visibilitychange', function () {
            if (document.hidden) {
                recoveryTimers.forEach(function (state) {
                    state.pause();
                });
            } else {
                recoveryTimers.forEach(function (state) {
                    state.resume();
                });
                if (Date.now() - lastPollStartedAt >= 5000) {
                    pollNotifications(true);
                }
            }
        });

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
                    if (toast) {
                        dismissToastElement(toast, true);
                    }
                    return;
                }

                const ackBtn = e.target.closest('[data-toast-ack]');
                if (ackBtn) {
                    const toast = ackBtn.closest('.edl-alert-toast');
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
                                if (toast) {
                                    queuePopupDeliveryAck(toast.dataset.notificationId);
                                    dismissToastElement(toast, true);
                                }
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
                    const toast = readLink.closest('.edl-alert-toast');
                    if (toast && toast.dataset.notificationId) {
                        queuePopupDeliveryAck(toast.dataset.notificationId);
                    }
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

        // Initial fetch (with cooldown-protected Zabbix check); subsequent polls self-schedule to match cooldown.
        pollNotifications(true);
    });
})();
