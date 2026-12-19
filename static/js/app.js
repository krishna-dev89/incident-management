document.addEventListener("DOMContentLoaded", () => {
    // Mobile navigation drawer
    const toggle = document.getElementById("nav-toggle");
    const drawer = document.getElementById("mobile-drawer");
    if (toggle && drawer) {
        toggle.addEventListener("click", () => {
            const isOpen = drawer.classList.toggle("open");
            toggle.setAttribute("aria-expanded", String(isOpen));
        });
    }

    // Debounced live search on queue filters
    const searchInput = document.querySelector('input[data-live-search="true"]');
    if (searchInput && searchInput.form) {
        let timer;
        searchInput.addEventListener("input", () => {
            clearTimeout(timer);
            timer = setTimeout(() => searchInput.form.submit(), 450);
        });
    }

    // Hover tooltips for SVG / CSS chart columns
    const tooltip = document.getElementById("chart-tooltip");
    if (tooltip) {
        document.querySelectorAll("[data-tooltip]").forEach((el) => {
            el.addEventListener("mouseenter", () => {
                tooltip.textContent = el.getAttribute("data-tooltip") || "";
                tooltip.style.display = "block";
            });
            el.addEventListener("mousemove", (event) => {
                const offset = 14;
                const left = Math.min(window.innerWidth - 220, event.clientX + offset);
                const top = Math.max(12, event.clientY - 34);
                tooltip.style.left = `${left}px`;
                tooltip.style.top = `${top}px`;
            });
            el.addEventListener("mouseleave", () => {
                tooltip.style.display = "none";
            });
        });
    }

    // Client-side file size hint (server still validates strictly)
    document.querySelectorAll("input[type='file'][data-max-mb]").forEach((input) => {
        input.addEventListener("change", () => {
            const maxMb = Number(input.getAttribute("data-max-mb") || "5");
            const file = input.files && input.files[0];
            const hint = input.closest("form")?.querySelector("[data-file-feedback]");
            if (!hint) return;
            if (!file) {
                hint.textContent = "";
                return;
            }
            const mb = file.size / (1024 * 1024);
            if (mb > maxMb) {
                hint.textContent = `Selected file is ${mb.toFixed(2)} MB (limit is ${maxMb} MB).`;
                hint.style.color = "#b91c1c";
            } else {
                hint.textContent = `Ready to upload: ${file.name} (${mb < 0.01 ? (file.size / 1024).toFixed(1) + " KB" : mb.toFixed(2) + " MB"})`;
                hint.style.color = "#166534";
            }
        });
    });
});
