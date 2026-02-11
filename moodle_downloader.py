#!/usr/bin/env python3
"""
Moodle PDF Downloader
Downloads PDF documents from your Moodle courses for offline studying.

Usage:
    python3 moodle_downloader.py

You will be prompted for your Moodle URL, username, and password.
PDFs are saved to a 'descargas/' folder organized by course name.
"""

import os
import re
import time
import getpass
from urllib.parse import urljoin, urlparse

from selenium import webdriver
from selenium.webdriver.chrome.service import Service
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC
from webdriver_manager.chrome import ChromeDriverManager


DOWNLOAD_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "descargas")


def setup_driver(download_dir):
    """Configure Chrome for automated PDF downloading."""
    chrome_options = Options()
    chrome_options.add_argument("--headless=new")
    chrome_options.add_argument("--no-sandbox")
    chrome_options.add_argument("--disable-dev-shm-usage")
    chrome_options.add_argument("--disable-gpu")

    prefs = {
        "download.default_directory": download_dir,
        "download.prompt_for_download": False,
        "plugins.always_open_pdf_externally": True,
        "download.directory_upgrade": True,
    }
    chrome_options.add_experimental_option("prefs", prefs)

    service = Service(ChromeDriverManager().install())
    driver = webdriver.Chrome(service=service, options=chrome_options)
    driver.implicitly_wait(10)
    return driver


def login(driver, moodle_url, username, password):
    """Log into Moodle."""
    login_url = urljoin(moodle_url, "/login/index.php")
    driver.get(login_url)

    try:
        user_field = WebDriverWait(driver, 15).until(
            EC.presence_of_element_located((By.ID, "username"))
        )
        pass_field = driver.find_element(By.ID, "password")

        user_field.clear()
        user_field.send_keys(username)
        pass_field.clear()
        pass_field.send_keys(password)

        login_btn = driver.find_element(By.ID, "loginbtn")
        login_btn.click()

        WebDriverWait(driver, 15).until(
            lambda d: "login" not in d.current_url.lower()
            or d.find_elements(By.CSS_SELECTOR, ".loginerrors, .alert-danger")
        )

        if "login" in driver.current_url.lower():
            print("ERROR: Login failed. Check your credentials.")
            return False

        print("Login successful!")
        return True

    except Exception as e:
        print(f"ERROR during login: {e}")
        return False


def get_courses(driver, moodle_url):
    """Get the list of enrolled courses."""
    dashboard_url = urljoin(moodle_url, "/my/")
    driver.get(dashboard_url)
    time.sleep(2)

    courses = []

    # Try multiple selectors that Moodle uses for course links
    selectors = [
        "a.aalink.coursename",
        ".course-listitem a",
        ".coursename a",
        "a[href*='/course/view.php']",
        ".card-title a",
    ]

    for selector in selectors:
        links = driver.find_elements(By.CSS_SELECTOR, selector)
        for link in links:
            href = link.get_attribute("href")
            name = link.text.strip()
            if href and "course/view.php" in href and name:
                courses.append({"name": name, "url": href})

    # Deduplicate by URL
    seen = set()
    unique_courses = []
    for c in courses:
        if c["url"] not in seen:
            seen.add(c["url"])
            unique_courses.append(c)

    return unique_courses


def sanitize_filename(name):
    """Remove invalid characters from filenames."""
    name = re.sub(r'[<>:"/\\|?*]', '_', name)
    name = name.strip('. ')
    return name[:200]


def get_pdfs_from_course(driver, course_url):
    """Find all PDF links within a course page."""
    driver.get(course_url)
    time.sleep(2)

    pdfs = []

    # Direct PDF links
    links = driver.find_elements(By.CSS_SELECTOR, "a[href]")
    for link in links:
        href = link.get_attribute("href") or ""
        text = link.text.strip()

        if any(href.lower().endswith(ext) for ext in [".pdf", ".PDF"]):
            pdfs.append({"name": text or "document", "url": href})
        elif "pluginfile.php" in href and "pdf" in href.lower():
            pdfs.append({"name": text or "document", "url": href})
        elif "/mod/resource/" in href or "/mod/url/" in href:
            # These might be PDF resources wrapped in Moodle links
            pdfs.append({"name": text or "resource", "url": href, "check": True})

    # Also look for resource/folder activity links
    resource_links = driver.find_elements(
        By.CSS_SELECTOR, "li.activity.resource a, li.activity.folder a"
    )
    for link in resource_links:
        href = link.get_attribute("href") or ""
        text = link.text.strip()
        if href and href not in [p["url"] for p in pdfs]:
            pdfs.append({"name": text or "resource", "url": href, "check": True})

    return pdfs


def download_pdf(driver, pdf_info, course_dir):
    """Download a single PDF file."""
    url = pdf_info["url"]
    name = sanitize_filename(pdf_info["name"])

    if pdf_info.get("check"):
        # Navigate to the resource page to find the actual PDF link
        driver.get(url)
        time.sleep(2)

        # Check if we were redirected to a PDF
        if driver.current_url.lower().endswith(".pdf") or "pluginfile" in driver.current_url:
            url = driver.current_url
        else:
            # Look for PDF links on the page
            inner_links = driver.find_elements(By.CSS_SELECTOR, "a[href*='.pdf'], a[href*='pluginfile']")
            pdf_found = False
            for inner in inner_links:
                href = inner.get_attribute("href") or ""
                if ".pdf" in href.lower() or "pluginfile" in href:
                    url = href
                    pdf_found = True
                    break
            if not pdf_found:
                return False

    if not name.lower().endswith(".pdf"):
        name += ".pdf"

    filepath = os.path.join(course_dir, name)

    # Use Selenium to navigate to the PDF URL (triggers download with our prefs)
    driver.get(url)
    time.sleep(3)

    # Check if file was downloaded to the default download dir
    downloaded_files = os.listdir(DOWNLOAD_DIR)
    pdf_files = [f for f in downloaded_files if f.lower().endswith(".pdf")]

    if pdf_files:
        # Move the most recently downloaded PDF to the course folder
        latest = max(
            [os.path.join(DOWNLOAD_DIR, f) for f in pdf_files],
            key=os.path.getmtime,
        )

        dest = os.path.join(course_dir, name)
        counter = 1
        while os.path.exists(dest):
            base, ext = os.path.splitext(name)
            dest = os.path.join(course_dir, f"{base}_{counter}{ext}")
            counter += 1

        os.rename(latest, dest)
        print(f"  Downloaded: {os.path.basename(dest)}")
        return True

    return False


def main():
    print("=" * 50)
    print("  Moodle PDF Downloader")
    print("=" * 50)
    print()

    default_url = "https://virtual.unphu.edu.do"
    moodle_url = input(f"Moodle URL [{default_url}]: ").strip() or default_url
    if not moodle_url.startswith("http"):
        moodle_url = "https://" + moodle_url

    username = input("Username: ").strip()
    password = getpass.getpass("Password: ")

    os.makedirs(DOWNLOAD_DIR, exist_ok=True)

    print("\nStarting Chrome...")
    driver = setup_driver(DOWNLOAD_DIR)

    try:
        if not login(driver, moodle_url, username, password):
            return

        print("\nFetching courses...")
        courses = get_courses(driver, moodle_url)

        if not courses:
            print("No courses found. Trying the course overview page...")
            driver.get(urljoin(moodle_url, "/my/courses.php"))
            time.sleep(2)
            courses = get_courses(driver, moodle_url)

        if not courses:
            print("Could not find any courses. Please check your Moodle URL.")
            return

        print(f"\nFound {len(courses)} course(s):")
        for i, course in enumerate(courses, 1):
            print(f"  {i}. {course['name']}")

        print()
        selection = input(
            "Enter course numbers to download (comma-separated, or 'all'): "
        ).strip()

        if selection.lower() == "all":
            selected = courses
        else:
            indices = [int(x.strip()) - 1 for x in selection.split(",") if x.strip().isdigit()]
            selected = [courses[i] for i in indices if 0 <= i < len(courses)]

        total_pdfs = 0

        for course in selected:
            course_name = sanitize_filename(course["name"])
            course_dir = os.path.join(DOWNLOAD_DIR, course_name)
            os.makedirs(course_dir, exist_ok=True)

            print(f"\n--- {course['name']} ---")
            pdfs = get_pdfs_from_course(driver, course["url"])

            if not pdfs:
                print("  No PDF documents found.")
                continue

            print(f"  Found {len(pdfs)} potential PDF(s)...")

            for pdf in pdfs:
                if download_pdf(driver, pdf, course_dir):
                    total_pdfs += 1

        print(f"\nDone! Downloaded {total_pdfs} PDF(s) to: {DOWNLOAD_DIR}")

    finally:
        driver.quit()


if __name__ == "__main__":
    main()
