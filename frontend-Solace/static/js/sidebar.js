const sidebarToggle = document.querySelector(".sidebar-toggle");

if (sidebarToggle) {
  sidebarToggle.setAttribute("aria-expanded", "false");
  sidebarToggle.hidden = false;

  const sidebar = sidebarToggle.closest(".sidebar");
  const currentPageLinks = [...sidebar.querySelectorAll(".nav-item")]
    .filter((link) => link.pathname === window.location.pathname && link.search === "");
  const pageLink = currentPageLinks.find((link) => link.getAttribute("aria-current") === "page");

  if (pageLink && currentPageLinks.some((link) => link.hash)) {
    const markCurrentLink = () => {
      const currentLink = currentPageLinks.find(
        (link) => link.hash && link.hash === window.location.hash
      ) || pageLink;

      for (const link of currentPageLinks) {
        link.classList.toggle("active", link === currentLink);
        if (link === currentLink) {
          link.setAttribute("aria-current", link.hash ? "location" : "page");
        } else {
          link.removeAttribute("aria-current");
        }
      }
    };

    markCurrentLink();
    window.addEventListener("hashchange", markCurrentLink);
  }

  sidebarToggle.addEventListener("click", () => {
    const expanded = sidebarToggle.getAttribute("aria-expanded") === "true";
    sidebarToggle.setAttribute("aria-expanded", String(!expanded));
  });

  sidebar.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && sidebarToggle.offsetWidth &&
        sidebarToggle.getAttribute("aria-expanded") === "true") {
      sidebarToggle.setAttribute("aria-expanded", "false");
      sidebarToggle.focus();
    }
  });
}
