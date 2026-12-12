#!/usr/bin/env python3
"""
Download papers from Sci-Hub using DOI list.
Run this on your local machine (which has Sci-Hub access).

Usage:
    python scihub_recover.py <doi_file> <output_dir>

Example:
    python scihub_recover.py dois.txt ./recovered_papers
"""
import sys
import pathlib
import json
import time
import requests
from urllib.parse import urljoin

# Sci-Hub mirrors to try (in order)
SCIHUB_MIRRORS = [
    "https://sci-hub.se/",
    "https://sci-hub.ru/",
    "https://sci-hub.st/",
    "https://scihub.pubmedcentral.nih.gov/",
]

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"


def fetch_from_scihub(doi, mirrors=None):
    """Fetch PDF from Sci-Hub. Returns (success, pdf_data, error_msg)"""
    if mirrors is None:
        mirrors = SCIHUB_MIRRORS
    
    for mirror in mirrors:
        try:
            url = urljoin(mirror, doi)
            resp = requests.get(
                url,
                headers={"User-Agent": UA},
                timeout=30,
                allow_redirects=True
            )
            
            if resp.status_code == 200:
                # Check if it's a PDF
                if resp.content.startswith(b"%PDF"):
                    return True, resp.content, None
                else:
                    # Might be HTML error page
                    continue
            elif resp.status_code == 404:
                return False, None, f"404 on {mirror}"
        except requests.Timeout:
            continue
        except Exception as e:
            continue
    
    return False, None, "All mirrors failed"


def main():
    if len(sys.argv) < 2:
        print("Usage: python scihub_recover.py <doi_file> [output_dir]")
        print("Example: python scihub_recover.py dois.txt ./papers")
        sys.exit(1)
    
    doi_file = sys.argv[1]
    out_dir = sys.argv[2] if len(sys.argv) > 2 else "recovered_papers"
    
    # Read DOIs
    if not pathlib.Path(doi_file).exists():
        print(f"Error: {doi_file} not found")
        sys.exit(1)
    
    dois = pathlib.Path(doi_file).read_text(encoding='utf-8').strip().split('\n')
    dois = [d.strip() for d in dois if d.strip()]
    
    pathlib.Path(out_dir).mkdir(exist_ok=True)
    
    print(f"Downloading {len(dois)} papers to {out_dir}/")
    print(f"Using mirrors: {SCIHUB_MIRRORS[0]}")
    print()
    
    results = {
        'success': [],
        'failed': [],
        'errors': {}
    }
    
    for i, doi in enumerate(dois, 1):
        safe_name = doi.replace('/', '_')
        out_file = pathlib.Path(out_dir) / f"{safe_name}.pdf"
        
        if out_file.exists():
            print(f"[{i:3d}/{len(dois)}] SKIP {doi} (exists)")
            results['success'].append(doi)
            continue
        
        success, data, error = fetch_from_scihub(doi)
        
        if success and data:
            out_file.write_bytes(data)
            sz = len(data) / 1024 / 1024
            print(f"[{i:3d}/{len(dois)}] OK   {doi:40s} {sz:6.2f} MB")
            results['success'].append(doi)
        else:
            print(f"[{i:3d}/{len(dois)}] FAIL {doi:40s} {error or 'unknown'}")
            results['failed'].append(doi)
            results['errors'][doi] = error or 'unknown'
        
        # Rate limit
        time.sleep(0.5)
    
    # Summary
    print()
    print(f"Downloaded: {len(results['success'])}/{len(dois)}")
    print(f"Failed: {len(results['failed'])}/{len(dois)}")
    
    # Save results
    results_file = pathlib.Path(out_dir) / 'results.json'
    results_file.write_text(json.dumps(results, indent=2), encoding='utf-8')
    print(f"Results saved to {results_file}")
    
    # Save failed DOIs for retry
    if results['failed']:
        failed_file = pathlib.Path(out_dir) / 'failed_dois.txt'
        failed_file.write_text('\n'.join(results['failed']), encoding='utf-8')
        print(f"Failed DOIs saved to {failed_file}")


if __name__ == '__main__':
    main()
