"""
Core monitoring engine: HTTP checks, SSL validation, screenshots, and image diff.
"""
import os
import ssl
import socket
import time
import hashlib
import logging
from datetime import datetime, timezone
from urllib.parse import urlparse

import requests
from PIL import Image, ImageChops, ImageStat
from selenium import webdriver
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.chrome.service import Service
from selenium.webdriver.support.ui import WebDriverWait
from webdriver_manager.chrome import ChromeDriverManager

from config import Config
from models import (
    get_all_sites, create_check, create_health_event,
    get_latest_check, get_setting
)

logger = logging.getLogger(__name__)

SCREENSHOTS_DIR = Config.SCREENSHOTS_DIR
BASELINES_DIR = Config.BASELINES_DIR


def _get_driver():
    opts = Options()
    opts.add_argument("--headless=new")
    opts.add_argument("--no-sandbox")
    opts.add_argument("--disable-dev-shm-usage")
    opts.add_argument("--disable-gpu")
    opts.add_argument("--window-size=1920,1080")
    opts.add_argument("--disable-extensions")
    opts.add_argument("--ignore-certificate-errors")
    chrome_bin = os.getenv("CHROME_BIN")
    if chrome_bin:
        opts.binary_location = chrome_bin
    chromedriver_path = os.getenv("CHROMEDRIVER_PATH")
    if chromedriver_path:
        service = Service(chromedriver_path)
    else:
        service = Service(ChromeDriverManager().install())
    driver = webdriver.Chrome(service=service, options=opts)
    driver.set_page_load_timeout(30)
    return driver


def check_http(url, timeout=15):
    """Perform HTTP check. Returns dict with status_code, response_time_ms, is_up, error."""
    result = {
        "status_code": None,
        "response_time_ms": None,
        "is_up": False,
        "error_message": None,
        "headers_json": None,
    }
    try:
        start = time.time()
        resp = requests.get(url, timeout=timeout, allow_redirects=True,
                            headers={"User-Agent": "SiteUpXR Monitor/1.0"})
        elapsed = (time.time() - start) * 1000
        result["status_code"] = resp.status_code
        result["response_time_ms"] = round(elapsed, 2)
        result["is_up"] = 200 <= resp.status_code < 400
        import json
        result["headers_json"] = json.dumps(dict(resp.headers))
    except requests.exceptions.Timeout:
        result["error_message"] = "Request timed out"
    except requests.exceptions.ConnectionError as e:
        result["error_message"] = f"Connection error: {str(e)[:200]}"
    except requests.exceptions.RequestException as e:
        result["error_message"] = f"Request failed: {str(e)[:200]}"
    return result


def check_ssl(url):
    """Check SSL certificate validity and expiry date."""
    result = {"ssl_valid": True, "ssl_expiry": None}
    parsed = urlparse(url)
    if parsed.scheme != "https":
        result["ssl_valid"] = None
        return result
    hostname = parsed.hostname
    port = parsed.port or 443
    try:
        ctx = ssl.create_default_context()
        with socket.create_connection((hostname, port), timeout=10) as sock:
            with ctx.wrap_socket(sock, server_hostname=hostname) as ssock:
                cert = ssock.getpeercert()
                expiry = datetime.strptime(cert["notAfter"], "%b %d %H:%M:%S %Y %Z")
                result["ssl_expiry"] = expiry.isoformat()
                result["ssl_valid"] = expiry > datetime.now()
    except Exception as e:
        result["ssl_valid"] = False
        logger.warning(f"SSL check failed for {url}: {e}")
    return result


def take_screenshot(url, site_id):
    """Take a screenshot of the given URL. Returns the relative file path."""
    os.makedirs(SCREENSHOTS_DIR, exist_ok=True)
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    filename = f"site_{site_id}_{timestamp}.png"
    filepath = os.path.join(SCREENSHOTS_DIR, filename)

    driver = None
    try:
        driver = _get_driver()
        driver.get(url)
        WebDriverWait(driver, 10).until(
            lambda d: d.execute_script("return document.readyState") == "complete"
        )
        time.sleep(2)  # Let JS finish rendering
        driver.save_screenshot(filepath)
        return f"screenshots/{filename}"
    except Exception as e:
        logger.error(f"Screenshot failed for {url}: {e}")
        return None
    finally:
        if driver:
            try:
                driver.quit()
            except Exception:
                pass


def compute_diff(current_path, site_id):
    """
    Compare current screenshot against baseline.
    Returns (diff_percent, diff_flagged) tuple.
    """
    baseline_path = os.path.join(BASELINES_DIR, f"site_{site_id}_baseline.png")
    if not os.path.exists(baseline_path):
        return 0.0, False

    abs_current = current_path
    if not os.path.isabs(current_path):
        abs_current = os.path.join(Config.BASE_DIR, "static", current_path)

    if not os.path.exists(abs_current):
        return 0.0, False

    try:
        baseline = Image.open(baseline_path).convert("RGB")
        current = Image.open(abs_current).convert("RGB")

        # Resize to same dimensions for comparison
        if baseline.size != current.size:
            current = current.resize(baseline.size, Image.LANCZOS)

        diff = ImageChops.difference(baseline, current)
        stat = ImageStat.Stat(diff)

        # Calculate percentage difference from mean of all channels
        # Max possible value per channel is 255
        diff_percent = (sum(stat.mean) / (3 * 255)) * 100
        diff_percent = round(diff_percent, 2)

        return diff_percent, False  # flagged is determined by caller using threshold
    except Exception as e:
        logger.error(f"Diff computation failed for site {site_id}: {e}")
        return 0.0, False


def set_baseline(site_id, screenshot_rel_path):
    """Copy a screenshot as the baseline for a site."""
    os.makedirs(BASELINES_DIR, exist_ok=True)
    src = os.path.join(Config.BASE_DIR, "static", screenshot_rel_path)
    dst = os.path.join(BASELINES_DIR, f"site_{site_id}_baseline.png")
    if os.path.exists(src):
        from shutil import copy2
        copy2(src, dst)
        return True
    return False


def run_check_for_site(site_dict):
    """Run a full check for a single site. Returns the check result dict."""
    site_id = site_dict["id"]
    url = site_dict["url"]
    threshold = site_dict.get("diff_threshold", Config.DIFF_THRESHOLD)

    logger.info(f"Checking site {site_id}: {url}")

    # HTTP check
    http_result = check_http(url)

    # SSL check
    ssl_result = check_ssl(url)

    # Screenshot
    screenshot_path = take_screenshot(url, site_id)

    # Diff engine
    diff_percent = 0.0
    diff_flagged = False
    if screenshot_path:
        diff_percent, _ = compute_diff(screenshot_path, site_id)
        diff_flagged = diff_percent > threshold

    # Build check record
    check_data = {
        "status_code": http_result["status_code"],
        "response_time_ms": http_result["response_time_ms"],
        "is_up": 1 if http_result["is_up"] else 0,
        "ssl_valid": 1 if ssl_result["ssl_valid"] else 0,
        "ssl_expiry": ssl_result["ssl_expiry"],
        "screenshot_path": screenshot_path,
        "diff_percent": diff_percent,
        "diff_flagged": 1 if diff_flagged else 0,
        "error_message": http_result["error_message"],
        "headers_json": http_result["headers_json"],
    }

    create_check(site_id, **check_data)

    # Create health events if needed
    if not http_result["is_up"]:
        msg = http_result["error_message"] or f"HTTP {http_result['status_code']}"
        create_health_event(site_id, "down", f"Site is DOWN: {msg}")

    if ssl_result["ssl_valid"] is False:
        create_health_event(site_id, "ssl_invalid", "SSL certificate is invalid or expired")

    if diff_flagged:
        create_health_event(
            site_id, "visual_change",
            f"Visual change detected: {diff_percent:.1f}% difference (threshold: {threshold}%)"
        )

    check_data["site_id"] = site_id
    check_data["url"] = url
    return check_data


def run_all_checks():
    """Run checks for all active sites. Returns list of results."""
    sites = get_all_sites(active_only=True)
    results = []
    for site in sites:
        try:
            result = run_check_for_site(dict(site))
            results.append(result)
        except Exception as e:
            logger.error(f"Check failed for site {site['id']}: {e}")
            results.append({"site_id": site["id"], "url": site["url"], "error": str(e)})
    return results
