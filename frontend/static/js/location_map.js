(function () {
    function escapeHtml(value) {
        const div = document.createElement('div');
        div.textContent = value == null ? '' : String(value);
        return div.innerHTML;
    }

    document.addEventListener('DOMContentLoaded', function () {
        const initialScript = document.getElementById('initial-map-data');
        const filterForm = document.getElementById('edlLocationFilterForm');
        const mapEl = document.getElementById('edlLeafletMap');
        const emptyOverlay = document.getElementById('edlNoMappedSitesMsg');
        const tableBody = document.getElementById('edlLocationTableBody');
        const paginationEl = document.getElementById('edlLocationPagination');
        const mapPanel = document.getElementById('edlLocationMapPanel');
        const listPanel = document.getElementById('edlLocationListPanel');
        const missingPanel = document.getElementById('edlMissingCoordsPanel');
        const missingBody = document.getElementById('edlMissingCoordsBody');
        const missingPanelCount = document.getElementById('missingPanelCount');

        if (!initialScript || !filterForm || !mapEl) {
            return;
        }

        let currentData = JSON.parse(initialScript.textContent);
        const markersBySiteId = new Map();
        let map = null;
        let markerLayer = null;

        if (typeof L !== 'undefined') {
            map = L.map('edlLeafletMap', { zoomControl: true }).setView([7.8731, 80.7718], 7);
            L.tileLayer('https://tile.openstreetmap.org/{z}/{x}/{y}.png', {
                maxZoom: 19,
                attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors'
            }).addTo(map);
            markerLayer = L.layerGroup().addTo(map);
        } else {
            const offlineHint = listPanel
                ? 'Map library unavailable offline. Use the Site Locations Directory below.'
                : 'Map library unavailable offline.';
            mapEl.innerHTML = `<div class="p-4 text-center text-secondary small">${offlineHint}</div>`;
        }

        function buildPopupHtml(marker) {
            const latDisplay = marker.latitude_display != null ? marker.latitude_display : marker.latitude;
            const lonDisplay = marker.longitude_display != null ? marker.longitude_display : marker.longitude;
            const groupedNote = (marker.grouped_sites && marker.grouped_sites.length)
                ? `<div class="mt-2 pt-2 border-top small"><strong>Co-located sites:</strong> ${marker.grouped_sites.map(g => `<a href="${escapeHtml(g.detail_url)}">${escapeHtml(g.site_name)}</a>`).join(', ')}</div>`
                : '';

            return `
                <div class="edl-map-popup">
                    <div class="fw-bold text-dark mb-1">${escapeHtml(marker.site_name)}</div>
                    <div class="small text-secondary mb-2">
                        <div><strong>Division:</strong> ${escapeHtml(marker.division)}</div>
                        <div><strong>Area Office:</strong> ${escapeHtml(marker.area_office)}</div>
                        <div><strong>District:</strong> ${escapeHtml(marker.district)}</div>
                        <div><strong>Address:</strong> ${escapeHtml(marker.full_address || '—')}</div>
                        <div><strong>Coordinates:</strong> <code>${escapeHtml(latDisplay)}, ${escapeHtml(lonDisplay)}</code></div>
                        <div><strong>Connections:</strong> ${escapeHtml(marker.connection_count)}</div>
                    </div>
                    <a href="${escapeHtml(marker.detail_url)}" class="btn btn-primary btn-sm w-100 text-white">
                        View Site Details
                    </a>
                    ${groupedNote}
                </div>
            `;
        }

        function renderMarkers(payload) {
            markersBySiteId.clear();
            const markers = payload.markers || [];

            if (emptyOverlay) {
                emptyOverlay.classList.toggle('d-none', markers.length > 0);
            }

            if (!map || !markerLayer) {
                return;
            }

            markerLayer.clearLayers();
            if (markers.length === 0) {
                return;
            }

            const bounds = [];
            markers.forEach(function (item) {
                const leafletMarker = L.marker([item.latitude, item.longitude]);
                leafletMarker.bindPopup(buildPopupHtml(item), {
                    maxWidth: 320,
                    autoPan: true,
                    autoPanPaddingTopLeft: L.point(20, 56),
                    autoPanPaddingBottomRight: L.point(20, 20)
                });
                leafletMarker.addTo(markerLayer);
                markersBySiteId.set(String(item.site_id), leafletMarker);
                if (Array.isArray(item.grouped_sites)) {
                    item.grouped_sites.forEach(function (grouped) {
                        if (grouped.site_id != null) {
                            markersBySiteId.set(String(grouped.site_id), leafletMarker);
                        }
                    });
                }
                bounds.push([item.latitude, item.longitude]);
            });

            if (bounds.length === 1) {
                map.setView(bounds[0], 13);
            } else {
                map.fitBounds(bounds, { padding: [40, 40], maxZoom: 14 });
            }

            setTimeout(function () {
                map.invalidateSize();
            }, 80);
        }

        function renderCounters(payload) {
            const matchingEl = document.getElementById('matchingSitesCount');
            const mappedEl = document.getElementById('mappedSitesCount');
            const unmappedEl = document.getElementById('unmappedSitesCount');
            const unmappedBadge = document.getElementById('unmappedBadge');
            const missingNotice = document.getElementById('missingCoordsNotice');

            if (matchingEl) matchingEl.textContent = payload.total_sites;
            if (mappedEl) mappedEl.textContent = payload.mapped_count;
            if (unmappedEl) unmappedEl.textContent = payload.unmapped_count;
            if (unmappedBadge) unmappedBadge.classList.toggle('d-none', payload.unmapped_count === 0);
            if (missingNotice) missingNotice.classList.toggle('d-none', payload.unmapped_count === 0);
        }

        function renderTableRows(payload) {
            if (!tableBody) {
                return;
            }
            if (paginationEl) {
                paginationEl.classList.add('d-none');
            }

            const sites = payload.sites || [];
            if (sites.length === 0) {
                tableBody.innerHTML = '<tr><td colspan="8" class="text-center py-5 text-secondary">No site locations match the current filter criteria.</td></tr>';
                return;
            }

            tableBody.innerHTML = sites.map(function (site) {
                const connLabel = `${site.connection_count} connection${site.connection_count === 1 ? '' : 's'}`;
                const coordsHtml = site.has_valid_coordinates
                    ? `<code class="text-dark">${escapeHtml(site.coordinates_display)}</code>`
                    : '<span class="badge text-bg-warning">Coordinates missing</span>';

                const locateBtn = site.has_valid_coordinates
                    ? `<button type="button" class="btn btn-outline-primary" data-zoom-site="${escapeHtml(site.id)}" data-lat="${escapeHtml(site.latitude)}" data-lon="${escapeHtml(site.longitude)}">Locate</button>`
                    : '';

                const editCoordsBtn = (!site.has_valid_coordinates && site.edit_url)
                    ? `<a href="${escapeHtml(site.edit_url)}" class="btn btn-outline-warning text-dark">Add Coords</a>`
                    : '';

                const rowAttrs = site.has_valid_coordinates
                    ? `class="edl-site-row" data-site-id="${escapeHtml(site.id)}" data-lat="${escapeHtml(site.latitude)}" data-lon="${escapeHtml(site.longitude)}"`
                    : `data-site-id="${escapeHtml(site.id)}"`;

                return `
                    <tr ${rowAttrs}>
                        <td class="fw-semibold">
                            <a href="${escapeHtml(site.detail_url)}" class="text-decoration-none edl-site-link">
                                ${escapeHtml(site.site_name)}
                            </a>
                        </td>
                        <td>${escapeHtml(site.division)}</td>
                        <td>${escapeHtml(site.area_office)}</td>
                        <td>${escapeHtml(site.district)}</td>
                        <td class="edl-address-col">${escapeHtml(site.full_address || '—')}</td>
                        <td><span class="badge rounded-pill text-bg-light border text-dark">${escapeHtml(connLabel)}</span></td>
                        <td class="text-nowrap small">${coordsHtml}</td>
                        <td class="text-end text-nowrap">
                            <div class="btn-group btn-group-sm" role="group">
                                ${locateBtn}
                                <a href="${escapeHtml(site.detail_url)}" class="btn btn-outline-secondary">Details</a>
                                ${editCoordsBtn}
                            </div>
                        </td>
                    </tr>
                `;
            }).join('');
        }

        function renderMissingCoordsPanel(payload) {
            if (!missingPanel || !missingBody) {
                return;
            }
            const unmapped = payload.unmapped_sites || [];
            if (missingPanelCount) {
                missingPanelCount.textContent = unmapped.length;
            }
            missingPanel.classList.toggle('d-none', unmapped.length === 0);
            if (unmapped.length === 0) {
                missingBody.innerHTML = '';
                return;
            }

            missingBody.innerHTML = unmapped.map(function (site) {
                const connLabel = `${site.connection_count} connection${site.connection_count === 1 ? '' : 's'}`;
                const actionHtml = site.edit_url
                    ? `<a href="${escapeHtml(site.edit_url)}" class="btn btn-warning btn-sm fw-semibold">Update Coordinates</a>`
                    : `<a href="${escapeHtml(site.detail_url)}" class="btn btn-outline-secondary btn-sm">View Site</a>`;
                return `
                    <tr>
                        <td class="fw-semibold">
                            <a href="${escapeHtml(site.detail_url)}" class="text-decoration-none edl-site-link">${escapeHtml(site.site_name)}</a>
                        </td>
                        <td>${escapeHtml(site.division)} &mdash; ${escapeHtml(site.area_office)}</td>
                        <td>${escapeHtml(site.district)}</td>
                        <td class="edl-address-col">${escapeHtml(site.full_address || '—')}</td>
                        <td>${escapeHtml(connLabel)}</td>
                        <td class="text-end text-nowrap">${actionHtml}</td>
                    </tr>
                `;
            }).join('');
        }

        function updateCascadedSelect(selectName, values, emptyLabel) {
            const selectEl = filterForm.querySelector(`[data-location-filter="${selectName}"]`);
            if (!selectEl || !Array.isArray(values)) {
                return;
            }
            const currentVal = selectEl.value;
            const normalized = values.map(function (entry) {
                if (entry && typeof entry === 'object') {
                    return { value: String(entry.id), label: String(entry.label) };
                }
                return { value: String(entry), label: String(entry) };
            });
            selectEl.innerHTML = `<option value="">${escapeHtml(emptyLabel)}</option>` +
                normalized.map(opt => `<option value="${escapeHtml(opt.value)}">${escapeHtml(opt.label)}</option>`).join('');
            const validSet = new Set(normalized.map(opt => opt.value));
            if (currentVal && validSet.has(currentVal)) {
                selectEl.value = currentVal;
            } else {
                selectEl.value = '';
            }
        }

        function buildQueryParams() {
            const formData = new FormData(filterForm);
            const params = new URLSearchParams();
            for (const [k, v] of formData.entries()) {
                const trimmed = String(v).trim();
                if (trimmed) {
                    params.set(k, trimmed);
                }
            }
            return params;
        }

        function fetchFilteredSites() {
            const apiUrl = filterForm.getAttribute('data-api-url');
            const params = buildQueryParams();
            const qs = params.toString();
            const targetUrl = qs ? `${apiUrl}?${qs}` : apiUrl;

            const browserUrl = qs ? `${window.location.pathname}?${qs}` : window.location.pathname;
            window.history.replaceState({}, '', browserUrl);

            fetch(targetUrl, { headers: { 'Accept': 'application/json' } })
                .then(function (resp) {
                    if (!resp.ok) {
                        throw new Error('Failed to load site locations');
                    }
                    return resp.json();
                })
                .then(function (payload) {
                    currentData = payload;
                    updateCascadedSelect('area_office', payload.available_area_offices, 'All Area Offices');
                    updateCascadedSelect('district', payload.available_districts, 'All Districts');
                    updateCascadedSelect('site', payload.available_sites, 'All Sites');
                    renderCounters(payload);
                    renderMarkers(payload);
                    renderTableRows(payload);
                    renderMissingCoordsPanel(payload);
                })
                .catch(function (err) {
                    console.error(err);
                });
        }

        function setViewMode(mode) {
            document.querySelectorAll('[data-view-mode]').forEach(function (btn) {
                const active = btn.getAttribute('data-view-mode') === mode;
                btn.classList.toggle('btn-light', active);
                btn.classList.toggle('fw-semibold', active);
                btn.classList.toggle('btn-outline-light', !active);
            });
            if (mapPanel) mapPanel.classList.toggle('d-none', mode === 'list');
            if (listPanel) listPanel.classList.toggle('d-none', mode === 'map');
            if (map && mode !== 'list') {
                setTimeout(function () { map.invalidateSize(); }, 100);
            }
        }

        function zoomToSite(siteId, lat, lon) {
            if (!map || !Number.isFinite(lat) || !Number.isFinite(lon)) {
                return;
            }
            if (mapPanel && mapPanel.classList.contains('d-none')) {
                setViewMode('split');
            }
            mapPanel.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
            map.invalidateSize();
            map.setView([lat, lon], 14, { animate: false });
            const marker = markersBySiteId.get(String(siteId));
            if (marker) {
                setTimeout(function () {
                    map.invalidateSize();
                    marker.openPopup();
                }, 60);
            }
        }

        // Initial render + invalidateSize after layout settles
        renderMarkers(currentData);
        if (map) {
            window.addEventListener('resize', function () {
                map.invalidateSize();
            });
            setTimeout(function () {
                map.invalidateSize();
            }, 200);
        }

        // Dynamic filtering without full page reload
        let debounceTimer = null;
        filterForm.addEventListener('submit', function (e) {
            e.preventDefault();
            fetchFilteredSites();
        });

        filterForm.querySelectorAll('select[data-location-filter]').forEach(function (selectEl) {
            selectEl.addEventListener('change', function () {
                fetchFilteredSites();
            });
        });

        filterForm.querySelectorAll('input[data-location-filter]').forEach(function (inputEl) {
            inputEl.addEventListener('input', function () {
                clearTimeout(debounceTimer);
                debounceTimer = setTimeout(fetchFilteredSites, 250);
            });
        });

        const clearBtn = document.getElementById('edlClearLocationFilters');
        if (clearBtn) {
            clearBtn.addEventListener('click', function () {
                filterForm.querySelectorAll('[data-location-filter]').forEach(function (el) {
                    el.value = '';
                });
                fetchFilteredSites();
            });
        }

        document.querySelectorAll('[data-view-mode]').forEach(function (btn) {
            btn.addEventListener('click', function () {
                setViewMode(btn.getAttribute('data-view-mode'));
            });
        });

        // Clicking either the Locate button or anywhere on a mapped row zooms to the marker
        if (tableBody) {
            tableBody.addEventListener('click', function (e) {
                const zoomBtn = e.target.closest('[data-zoom-site]');
                if (zoomBtn) {
                    zoomToSite(
                        zoomBtn.getAttribute('data-zoom-site'),
                        parseFloat(zoomBtn.getAttribute('data-lat')),
                        parseFloat(zoomBtn.getAttribute('data-lon'))
                    );
                    return;
                }
                if (e.target.closest('a, button')) {
                    return;
                }
                const row = e.target.closest('tr[data-lat][data-lon]');
                if (row) {
                    zoomToSite(
                        row.getAttribute('data-site-id'),
                        parseFloat(row.getAttribute('data-lat')),
                        parseFloat(row.getAttribute('data-lon'))
                    );
                }
            });
        }
    });
})();
