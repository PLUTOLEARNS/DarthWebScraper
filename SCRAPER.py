import threading
import requests
from bs4 import BeautifulSoup
from concurrent.futures import ThreadPoolExecutor, as_completed
import time
import random
import logging
import json
import hashlib
import sqlite3
from urllib.parse import urljoin, urlparse
from dataclasses import dataclass
from typing import List, Dict, Optional, Callable
import queue
import signal
import sys
from pathlib import Path

@dataclass
class ScrapingResult:

    url: str
    title: str
    content: str
    links: List[str]
    timestamp: float
    status_code: int
    response_time: float
    content_hash: str

class DarkWebScraperPro:
    
    def __init__(self, config: Dict = None):
        # Configuration with sensible defaults
        self.config = {
            'max_workers': 50,
            'max_retries': 3,
            'base_delay': 1,
            'max_delay': 30,
            'timeout': 15,
            'database_path': 'darkweb_scraper.db',
            'log_level': 'INFO',
            'user_agents_file': 'user_agents.txt',
            'proxy_rotation': True,
            'content_dedup': True,
            'save_raw_html': False
        }
        
        if config:
            self.config.update(config)
        
        # Initialize components
        self._setup_logging()
        self._setup_database()
        self._load_user_agents()
        self._setup_proxies()
        
        # Threading components
        self.results_queue = queue.Queue()
        self.shutdown_event = threading.Event()
        self.stats = {
            'total_urls': 0,
            'successful_scrapes': 0,
            'failed_scrapes': 0,
            'duplicate_content': 0,
            'start_time': time.time()
        }
        
        # Setup signal handlers for graceful shutdown
        signal.signal(signal.SIGINT, self._signal_handler)
        signal.signal(signal.SIGTERM, self._signal_handler)
        
    def _setup_logging(self):
        """Configure comprehensive logging"""
        log_format = '%(asctime)s - %(name)s - %(levelname)s - %(message)s'
        logging.basicConfig(
            level=getattr(logging, self.config['log_level']),
            format=log_format,
            handlers=[
                logging.FileHandler('darkweb_scraper.log'),
                logging.StreamHandler(sys.stdout)
            ]
        )
        self.logger = logging.getLogger('DarkWebScraper')
        
    def _setup_database(self):
        """Initialize SQLite database for results persistence"""
        self.db_path = self.config['database_path']
        with sqlite3.connect(self.db_path) as conn:
            conn.execute('''
                CREATE TABLE IF NOT EXISTS scraping_results (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    url TEXT NOT NULL,
                    title TEXT,
                    content TEXT,
                    links TEXT,
                    timestamp REAL,
                    status_code INTEGER,
                    response_time REAL,
                    content_hash TEXT UNIQUE
                )
            ''')
            conn.execute('''
                CREATE INDEX IF NOT EXISTS idx_url ON scraping_results(url)
            ''')
            conn.execute('''
                CREATE INDEX IF NOT EXISTS idx_hash ON scraping_results(content_hash)
            ''')
            
    def _load_user_agents(self):
        """Load user agents for rotation"""
        self.user_agents = [
            'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/91.0.4472.124 Safari/537.36',
            'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/91.0.4472.124 Safari/537.36',
            'Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/91.0.4472.124 Safari/537.36',
            'Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:89.0) Gecko/20100101 Firefox/89.0',
            'Mozilla/5.0 (Macintosh; Intel Mac OS X 10.15; rv:89.0) Gecko/20100101 Firefox/89.0'
        ]
        
        # Try to load from file if it exists
        ua_file = Path(self.config['user_agents_file'])
        if ua_file.exists():
            with open(ua_file, 'r') as f:
                file_agents = [line.strip() for line in f if line.strip()]
                if file_agents:
                    self.user_agents.extend(file_agents)
                    
    def _setup_proxies(self):
        """Configure proxy rotation for better anonymity"""
        self.proxies = [
            {
                'http': 'socks5h://localhost:9050',
                'https': 'socks5h://localhost:9050'
            },
            # Add more proxy configurations here
        ]
        
    def _signal_handler(self, signum, frame):
        """Handle shutdown signals gracefully"""
        self.logger.info(f"Received signal {signum}, shutting down gracefully...")
        self.shutdown_event.set()
        
    def _get_random_headers(self) -> Dict[str, str]:
        """Generate randomized headers for requests"""
        return {
            'User-Agent': random.choice(self.user_agents),
            'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8',
            'Accept-Language': 'en-US,en;q=0.5',
            'Accept-Encoding': 'gzip, deflate',
            'DNT': '1',
            'Connection': 'keep-alive',
            'Upgrade-Insecure-Requests': '1'
        }
        
    def _calculate_backoff_delay(self, attempt: int) -> float:
        """Calculate exponential backoff delay"""
        delay = min(
            self.config['base_delay'] * (2 ** attempt) + random.uniform(0, 1),
            self.config['max_delay']
        )
        return delay
        
    def _fetch_with_retry(self, url: str) -> Optional[requests.Response]:
        """Fetch URL with retry logic and exponential backoff"""
        for attempt in range(self.config['max_retries']):
            if self.shutdown_event.is_set():
                return None
                
            try:
                # Random delay for rate limiting
                time.sleep(random.uniform(0.5, 2.0))
                
                # Setup request parameters
                headers = self._get_random_headers()
                proxies = random.choice(self.proxies) if self.config['proxy_rotation'] else self.proxies[0]
                
                start_time = time.time()
                response = requests.get(
                    url,
                    headers=headers,
                    proxies=proxies,
                    timeout=self.config['timeout'],
                    allow_redirects=True,
                    verify=False  # For onion sites
                )
                response_time = time.time() - start_time
                
                response.raise_for_status()
                response.response_time = response_time
                
                self.logger.debug(f"Successfully fetched {url} (attempt {attempt + 1})")
                return response
                
            except requests.RequestException as e:
                self.logger.warning(f"Attempt {attempt + 1} failed for {url}: {str(e)}")
                
                if attempt < self.config['max_retries'] - 1:
                    delay = self._calculate_backoff_delay(attempt)
                    self.logger.debug(f"Retrying {url} in {delay:.2f} seconds")
                    time.sleep(delay)
                else:
                    self.logger.error(f"All retry attempts failed for {url}")
                    
        return None
        
    def _extract_content(self, response: requests.Response, url: str) -> Optional[ScrapingResult]:
        """Extract and structure content from HTTP response"""
        try:
            soup = BeautifulSoup(response.text, 'html.parser')
            
            # Extract title
            title_tag = soup.find('title')
            title = title_tag.get_text().strip() if title_tag else ''
            
            # Extract main content (remove scripts, styles, etc.)
            for script in soup(["script", "style", "nav", "footer", "aside"]):
                script.decompose()
                
            # Get clean text content
            content = soup.get_text()
            content = ' '.join(content.split())  # Normalize whitespace
            
            # Extract all links
            links = []
            for link in soup.find_all('a', href=True):
                href = link['href']
                absolute_url = urljoin(url, href)
                links.append(absolute_url)
            
            # Calculate content hash for deduplication
            content_hash = hashlib.sha256(content.encode()).hexdigest()
            
            return ScrapingResult(
                url=url,
                title=title,
                content=content,
                links=links,
                timestamp=time.time(),
                status_code=response.status_code,
                response_time=getattr(response, 'response_time', 0),
                content_hash=content_hash
            )
            
        except Exception as e:
            self.logger.error(f"Error extracting content from {url}: {str(e)}")
            return None
            
    def _save_result(self, result: ScrapingResult) -> bool:
        """Save result to database with deduplication"""
        try:
            with sqlite3.connect(self.db_path) as conn:
                if self.config['content_dedup']:
                    # Check if content already exists
                    cursor = conn.execute(
                        'SELECT id FROM scraping_results WHERE content_hash = ?',
                        (result.content_hash,)
                    )
                    if cursor.fetchone():
                        self.stats['duplicate_content'] += 1
                        self.logger.debug(f"Duplicate content detected for {result.url}")
                        return False
                
                # Insert new result
                conn.execute('''
                    INSERT INTO scraping_results 
                    (url, title, content, links, timestamp, status_code, response_time, content_hash)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ''', (
                    result.url, result.title, result.content, 
                    json.dumps(result.links), result.timestamp,
                    result.status_code, result.response_time, result.content_hash
                ))
                
                return True
                
        except sqlite3.IntegrityError:
            self.stats['duplicate_content'] += 1
            self.logger.debug(f"Duplicate content hash for {result.url}")
            return False
        except Exception as e:
            self.logger.error(f"Error saving result for {result.url}: {str(e)}")
            return False
            
    def _worker(self, url: str) -> None:
        """Worker function for threading"""
        try:
            self.logger.info(f"Scraping: {url}")
            
            # Fetch content
            response = self._fetch_with_retry(url)
            if not response:
                self.stats['failed_scrapes'] += 1
                return
                
            # Extract content
            result = self._extract_content(response, url)
            if not result:
                self.stats['failed_scrapes'] += 1
                return
                
            # Save result
            if self._save_result(result):
                self.stats['successful_scrapes'] += 1
                self.logger.info(f"Successfully scraped and saved: {url}")
            
            # Add to results queue for real-time processing
            self.results_queue.put(result)
            
        except Exception as e:
            self.logger.error(f"Worker error for {url}: {str(e)}")
            self.stats['failed_scrapes'] += 1
            
    def scrape_urls(self, urls: List[str], progress_callback: Callable = None) -> List[ScrapingResult]:
        self.stats['total_urls'] = len(urls)
        self.logger.info(f"Starting scraping of {len(urls)} URLs with {self.config['max_workers']} workers")
        
        results = []
        
        try:
            with ThreadPoolExecutor(max_workers=self.config['max_workers']) as executor:
                # Submit all tasks
                future_to_url = {executor.submit(self._worker, url): url for url in urls}
                
                # Process completed tasks
                for future in as_completed(future_to_url):
                    if self.shutdown_event.is_set():
                        self.logger.info("Shutdown requested, cancelling remaining tasks")
                        break
                        
                    url = future_to_url[future]
                    try:
                        future.result()  # This will raise any exception from the worker
                    except Exception as e:
                        self.logger.error(f"Future exception for {url}: {str(e)}")
                        self.stats['failed_scrapes'] += 1
                        
                    # Check for results in queue
                    try:
                        while not self.results_queue.empty():
                            result = self.results_queue.get_nowait()
                            results.append(result)
                            
                            if progress_callback:
                                progress = (self.stats['successful_scrapes'] + self.stats['failed_scrapes']) / self.stats['total_urls']
                                progress_callback(progress, result)
                                
                    except queue.Empty:
                        pass
                        
        except KeyboardInterrupt:
            self.logger.info("Keyboard interrupt received, shutting down...")
            self.shutdown_event.set()
            
        self._print_stats()
        return results
        
    def _print_stats(self):
        """Print scraping statistics"""
        duration = time.time() - self.stats['start_time']
        success_rate = (self.stats['successful_scrapes'] / self.stats['total_urls']) * 100 if self.stats['total_urls'] > 0 else 0
        
        self.logger.info("=" * 50)
        self.logger.info("SCRAPING STATISTICS")
        self.logger.info("=" * 50)
        self.logger.info(f"Total URLs: {self.stats['total_urls']}")
        self.logger.info(f"Successful: {self.stats['successful_scrapes']}")
        self.logger.info(f"Failed: {self.stats['failed_scrapes']}")
        self.logger.info(f"Duplicates: {self.stats['duplicate_content']}")
        self.logger.info(f"Success Rate: {success_rate:.2f}%")
        self.logger.info(f"Duration: {duration:.2f} seconds")
        self.logger.info(f"Rate: {self.stats['successful_scrapes'] / duration:.2f} URLs/second")
        self.logger.info("=" * 50)
        
    def export_results(self, format_type: str = 'json', filename: str = None) -> Optional[str]:
        """
        Export results to various formats
        
        Args:
            format_type: 'json', 'csv', or 'txt'
            filename: Output filename (auto-generated if None)
            
        Returns:
            Path to exported file or None if export failed
        """
        if not filename:
            timestamp = int(time.time())
            filename = f"darkweb_scrape_{timestamp}.{format_type}"
            
        try:
            with sqlite3.connect(self.db_path) as conn:
                cursor = conn.execute('''
                    SELECT url, title, content, links, timestamp, status_code, response_time 
                    FROM scraping_results 
                    ORDER BY timestamp DESC
                ''')
                results = cursor.fetchall()
                
            if format_type == 'json':
                export_data = []
                for row in results:
                    export_data.append({
                        'url': row[0],
                        'title': row[1],
                        'content': row[2],
                        'links': json.loads(row[3]) if row[3] else [],
                        'timestamp': row[4],
                        'status_code': row[5],
                        'response_time': row[6]
                    })
                    
                with open(filename, 'w', encoding='utf-8') as f:
                    json.dump(export_data, f, indent=2, ensure_ascii=False)
                    
            elif format_type == 'csv':
                import csv
                with open(filename, 'w', newline='', encoding='utf-8') as f:
                    writer = csv.writer(f)
                    writer.writerow(['URL', 'Title', 'Content Length', 'Links Count', 'Timestamp', 'Status Code', 'Response Time'])
                    for row in results:
                        links = json.loads(row[3]) if row[3] else []
                        writer.writerow([
                            row[0], row[1], len(row[2]) if row[2] else 0,
                            len(links), row[4], row[5], row[6]
                        ])
                        
            self.logger.info(f"Results exported to {filename}")
            return filename
            
        except Exception as e:
            self.logger.error(f"Error exporting results: {str(e)}")
            return None

def demo_scraper():
    """Demonstration of the scraper with example configuration"""
    

    demo_urls = [
        'http://example1forum.onion/index.php',
        'http://example2market.onion/listings',
        'http://example3news.onion/articles',

    ]
    config = {
        'max_workers': 10,
        'max_retries': 2,
        'base_delay': 2,
        'log_level': 'INFO',
        'content_dedup': True
    }
    scraper = DarkWebScraperPro(config)

    def progress_callback(progress, result):
        print(f"Progress: {progress*100:.1f}% - Latest: {result.title[:50]}")

    results = scraper.scrape_urls(demo_urls, progress_callback)

    json_file = scraper.export_results('json')
    csv_file = scraper.export_results('csv')
    
    print(f"\nScraping completed!")
    print(f"JSON export: {json_file}")
    print(f"CSV export: {csv_file}")
    
    return results

if __name__ == "__main__":
    demo_results = demo_scraper()
