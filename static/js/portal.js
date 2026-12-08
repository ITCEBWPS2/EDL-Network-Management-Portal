document.addEventListener('DOMContentLoaded', function () {
    const toggleBtn = document.querySelector('[data-password-toggle]');
    if (toggleBtn) {
        const targetId = toggleBtn.getAttribute('data-password-toggle');
        const passwordInput = document.getElementById(targetId);
        const eyeOpen = toggleBtn.querySelector('[data-eye-open]');
        const eyeClosed = toggleBtn.querySelector('[data-eye-closed]');
        const toggleLabel = toggleBtn.querySelector('[data-toggle-label]');

        if (passwordInput) {
            toggleBtn.addEventListener('click', function () {
                const isHidden = passwordInput.getAttribute('type') === 'password';
                passwordInput.setAttribute('type', isHidden ? 'text' : 'password');
                toggleBtn.setAttribute('aria-label', isHidden ? 'Hide password' : 'Show password');
                toggleBtn.setAttribute('aria-pressed', isHidden ? 'true' : 'false');

                if (eyeOpen && eyeClosed) {
                    eyeOpen.classList.toggle('d-none', isHidden);
                    eyeClosed.classList.toggle('d-none', !isHidden);
                }
                if (toggleLabel) {
                    toggleLabel.textContent = isHidden ? 'Hide' : 'Show';
                }
            });
        }
    }

    const filtersCollapse = document.getElementById('advancedFiltersCollapse');
    const filtersToggleBtn = document.querySelector('[data-bs-target="#advancedFiltersCollapse"]');
    if (filtersCollapse && filtersToggleBtn) {
        filtersCollapse.addEventListener('shown.bs.collapse', function () {
            filtersToggleBtn.textContent = 'Hide Advanced Filters';
        });
        filtersCollapse.addEventListener('hidden.bs.collapse', function () {
            filtersToggleBtn.textContent = 'Show Advanced Filters';
        });
    }

    const hierarchyEl = document.getElementById('edl-site-hierarchy');
    const areaSelect = document.getElementById('id_area_office');
    const districtSelect = document.getElementById('id_district');
    const siteSelect = document.getElementById('id_site');
    if (hierarchyEl && areaSelect && districtSelect) {
        const sites = JSON.parse(hierarchyEl.textContent) || [];

        function uniqueSorted(values) {
            const seen = Object.create(null);
            const out = [];
            for (let i = 0; i < values.length; i++) {
                const v = (values[i] || '').trim();
                if (v && !seen[v]) {
                    seen[v] = true;
                    out.push(v);
                }
            }
            out.sort(function (a, b) {
                return a.localeCompare(b);
            });
            return out;
        }

        function rebuildSelect(selectEl, items, emptyLabel, currentValue) {
            let preserved = '';
            selectEl.innerHTML = '';
            const defaultOpt = document.createElement('option');
            defaultOpt.value = '';
            defaultOpt.textContent = emptyLabel;
            selectEl.appendChild(defaultOpt);

            for (let i = 0; i < items.length; i++) {
                const opt = document.createElement('option');
                opt.value = items[i].value;
                opt.textContent = items[i].label;
                if (currentValue && items[i].value === currentValue) {
                    preserved = currentValue;
                }
                selectEl.appendChild(opt);
            }
            selectEl.value = preserved;
        }

        function syncDistricts(preserveDistrict) {
            const areaVal = areaSelect.value;
            const filtered = areaVal
                ? sites.filter(function (s) { return s.area_office === areaVal; })
                : sites;
            const districts = uniqueSorted(filtered.map(function (s) { return s.district; }));
            const items = districts.map(function (d) { return { value: d, label: d }; });
            rebuildSelect(districtSelect, items, 'All Districts', preserveDistrict ? districtSelect.value : '');
        }

        function syncSites(preserveSite) {
            if (!siteSelect) {
                return;
            }
            const areaVal = areaSelect.value;
            const districtVal = districtSelect.value;
            const filtered = sites.filter(function (s) {
                if (areaVal && s.area_office !== areaVal) return false;
                if (districtVal && s.district !== districtVal) return false;
                return true;
            });
            filtered.sort(function (a, b) {
                return (a.site_name || '').localeCompare(b.site_name || '');
            });
            const items = filtered.map(function (s) {
                return { value: s.id, label: s.label };
            });
            rebuildSelect(siteSelect, items, 'All Sites', preserveSite ? siteSelect.value : '');
        }

        areaSelect.addEventListener('change', function () {
            syncDistricts(true);
            syncSites(true);
        });

        districtSelect.addEventListener('change', function () {
            syncSites(true);
        });
    }
});
