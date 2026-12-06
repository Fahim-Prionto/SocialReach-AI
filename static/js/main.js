document.addEventListener('DOMContentLoaded', function () {

    // ─────────────────────────────────────────────
    // 1. Password Visibility Toggle
    // ─────────────────────────────────────────────
    document.querySelectorAll('.password-toggle').forEach(toggle => {
        toggle.addEventListener('click', function (e) {
            e.preventDefault();
            const targetId = this.getAttribute('data-target');
            const input = targetId
                ? document.getElementById(targetId)
                : this.closest('.password-input-group')?.querySelector('input');
            if (!input) return;
            const icon = this.querySelector('i');
            if (input.type === 'password') {
                input.type = 'text';
                icon?.classList.replace('fa-eye', 'fa-eye-slash');
            } else {
                input.type = 'password';
                icon?.classList.replace('fa-eye-slash', 'fa-eye');
            }
        });
    });

    // ─────────────────────────────────────────────
    // 2. Form Submit Loading State
    // ─────────────────────────────────────────────
    document.querySelectorAll('.needs-loading').forEach(form => {
        form.addEventListener('submit', function () {
            const submitBtn = this.querySelector('button[type="submit"]');
            if (submitBtn && !submitBtn.disabled) {
                submitBtn.disabled = true;
                submitBtn.dataset.originalText = submitBtn.innerHTML;
                submitBtn.innerHTML = `<span class="spinner-border spinner-border-sm me-2" role="status" aria-hidden="true"></span>Processing...`;
            }
        });
    });

    // ─────────────────────────────────────────────
    // 3. Auto-dismiss Alerts after 5 seconds
    // ─────────────────────────────────────────────
    document.querySelectorAll('.alert-dismissible').forEach(alert => {
        setTimeout(() => {
            if (typeof bootstrap !== 'undefined') {
                const bsAlert = bootstrap.Alert.getOrCreateInstance(alert);
                bsAlert?.close();
            }
        }, 5000);
    });

    // ─────────────────────────────────────────────
    // 4. Sidebar Toggle for Mobile
    // ─────────────────────────────────────────────
    const sidebarToggle = document.getElementById('sidebarToggle');
    if (sidebarToggle) {
        sidebarToggle.addEventListener('click', function () {
            document.body.classList.toggle('sidebar-open');
        });
    }

    // Close sidebar when overlay is clicked (mobile)
    const sidebarOverlay = document.querySelector('.sidebar-overlay');
    if (sidebarOverlay) {
        sidebarOverlay.addEventListener('click', function () {
            document.body.classList.remove('sidebar-open');
        });
    }

    // Close sidebar when clicking outside on mobile
    document.addEventListener('click', function (e) {
        const sidebar = document.querySelector('.sidebar');
        if (
            sidebar &&
            document.body.classList.contains('sidebar-open') &&
            !sidebar.contains(e.target) &&
            !sidebarToggle?.contains(e.target)
        ) {
            document.body.classList.remove('sidebar-open');
        }
    });

    // ─────────────────────────────────────────────
    // 5. Notification Dropdown Counter Update (AJAX)
    // ─────────────────────────────────────────────
    document.querySelectorAll('[data-mark-read-url]').forEach(btn => {
        btn.addEventListener('click', function () {
            const url = this.getAttribute('data-mark-read-url');
            if (!url) return;
            fetch(url, {
                method: 'POST',
                headers: {
                    'X-Requested-With': 'XMLHttpRequest',
                    'X-CSRFToken': document.querySelector('[name=csrfmiddlewaretoken]')?.value || '',
                },
            }).then(res => {
                if (res.ok) {
                    // Remove unread badge
                    const badge = this.closest('.dropdown-item')?.querySelector('.badge');
                    badge?.remove();
                    // Update topbar badge
                    const bellBadge = document.querySelector('.position-absolute.bg-danger.rounded-pill');
                    if (bellBadge) {
                        const current = parseInt(bellBadge.textContent, 10);
                        if (!isNaN(current)) {
                            if (current <= 1) {
                                bellBadge.remove();
                            } else {
                                bellBadge.textContent = current - 1;
                            }
                        }
                    }
                }
            }).catch(() => {});
        });
    });

    // ─────────────────────────────────────────────
    // 6. Business Selector Auto-submit on Select
    // ─────────────────────────────────────────────
    const bizSwitcher = document.getElementById('businessSwitcherSelect');
    if (bizSwitcher) {
        bizSwitcher.addEventListener('change', function () {
            this.closest('form')?.submit();
        });
    }

    // ─────────────────────────────────────────────
    // 7. Topbar Search Focus Toggle
    // ─────────────────────────────────────────────
    const searchToggle = document.getElementById('searchToggleMobile');
    if (searchToggle) {
        searchToggle.addEventListener('click', function () {
            const searchBox = document.querySelector('.topbar-search');
            searchBox?.classList.toggle('d-none');
            searchBox?.querySelector('input')?.focus();
        });
    }

    // ─────────────────────────────────────────────
    // 8. Active nav-link highlight (dynamic fallback)
    // ─────────────────────────────────────────────
    const currentPath = window.location.pathname;
    document.querySelectorAll('.sidebar-link').forEach(link => {
        if (link.getAttribute('href') === currentPath) {
            link.classList.add('active');
        }
    });

});
