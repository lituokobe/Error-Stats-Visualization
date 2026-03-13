import re
import json
import hashlib
import portalocker
from datetime import datetime, date
from pathlib import Path
import pandas as pd
from functionals.config import PATTERNS_FILE, AGGREGATES_FILE, STATE_FILE

class FileLocker:
    """Context manager for cross‑platform file locking"""

    def __init__(self, filepath: Path):
        self.filepath = filepath
        self.lockfile = filepath.with_suffix(filepath.suffix + '.lock')
        self.f = None

    def __enter__(self):
        self.f = open(self.lockfile, 'w')
        portalocker.lock(self.f, portalocker.LOCK_EX)
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        if self.f:
            portalocker.unlock(self.f)
            self.f.close()

            # ✅ Clean up lock file after use
            try:
                self.lockfile.unlink(missing_ok=True)
            except Exception:
                pass  # Ignore cleanup errors - not critical
        return False


class PatternRegistry:
    """
    Dimension Table: Stores unique error patterns
    One dict per error type with metadata
    """

    def __init__(self, filepath: Path):
        self.filepath = filepath
        self.patterns: dict[str, dict] = self._load()
        self.filepath.parent.mkdir(parents=True, exist_ok=True)

    def _load(self) -> dict[str, dict]:
        """Load patterns from JSON"""
        if self.filepath.exists():
            try:
                with open(self.filepath, 'r', encoding='utf-8') as f:
                    return json.load(f)
            except (json.JSONDecodeError, IOError):
                return {}
        return {}

    def _save(self):
        """Persist patterns to JSON"""
        with open(self.filepath, 'w', encoding='utf-8') as f:
            json.dump(self.patterns, f, indent=2, ensure_ascii=False)

    def get_or_create_pattern(self, signature: str) -> tuple[str, dict, bool]:
        """
        Get existing pattern or create new one

        Returns:
            (pattern_id, pattern_dict, is_new)
        """
        pattern_id = hashlib.md5(signature.encode()).hexdigest()

        if pattern_id in self.patterns:
            return (pattern_id, self.patterns[pattern_id], False)
        else:
            pattern = self._create_pattern_dict(signature, pattern_id)
            self.patterns[pattern_id] = pattern
            self._save()
            return (pattern_id, pattern, True)

    @staticmethod
    def _create_pattern_dict(signature: str, pattern_id: str) -> dict:
        """
        Generate UNIQUE error_name guaranteed per FULL stack trace.
        Strategy: Base name + truncated hash of full signature → human-readable + collision-proof
        """
        # 1. Generate human-readable anchor from TOP FRAME (first line of signature)
        first_line = signature.split('\n')[0] if signature else 'unknown'
        match = re.match(r'(\w+)\(\)\s+(.+?):(\d+)', first_line)
        if match:
            func, file, line = match.groups()
            filename = Path(file).name
            base_name = f"{func}_{filename}_line{line}"
        else:
            base_name = f"error_{pattern_id[:8]}"

        # 2. 🔑 Append TRUNCATED HASH of FULL SIGNATURE
        #    - Ensures uniqueness across ALL possible stack variations
        #    - Survives registry reloads, concurrent ingestion, manual edits
        #    - Still human-scannable (base name visible)
        sig_hash = hashlib.md5(signature.encode()).hexdigest()[:6]  # 6-char = 16M combos, negligible collision risk
        error_name = f"{base_name}_{sig_hash}"

        return {
            'pattern_id': pattern_id,  # Full MD5 of signature (source of truth)
            'error_name': error_name,  # Human-readable + UNIQUE (e.g., "curl_exec_Http_line131_a3f9c2")
            'signature': signature,
            'created_at': datetime.now().isoformat(),
            'total_occurrences': 0,
            'first_seen': None,
            'last_seen': None
        }

    def update_pattern_stats(self, pattern_id: str, count: int,
                             first_seen: datetime, last_seen: datetime):
        """Update pattern statistics from aggregated source_data"""
        if pattern_id in self.patterns:
            self.patterns[pattern_id]['total_occurrences'] += count
            if self.patterns[pattern_id]['first_seen'] is None:
                self.patterns[pattern_id]['first_seen'] = first_seen.isoformat()
            self.patterns[pattern_id]['last_seen'] = last_seen.isoformat()
            self._save()

    def get_pattern(self, pattern_id: str) -> dict|None:
        """Get pattern by ID"""
        return self.patterns.get(pattern_id)

    def get_all_patterns(self) -> list[dict]:
        """Get all patterns as list"""
        return list(self.patterns.values())

    def get_pattern_count(self) -> int:
        """Get total number of unique patterns"""
        return len(self.patterns)


class DailyAggregateStore:
    """
    Stores daily aggregated counts (CSV format)
    One row per (date, pattern_id) combination
    """

    COLUMNS = ['date', 'pattern_id', 'error_name', 'count', 'unique_pids', 'signature']

    def __init__(self, filepath: Path):
        self.filepath = filepath
        self.df: pd.DataFrame = self._load()
        self.filepath.parent.mkdir(parents=True, exist_ok=True)

    def _load(self) -> pd.DataFrame:
        """Load aggregates from CSV"""
        if self.filepath.exists():
            try:
                df = pd.read_csv(self.filepath)
                df['date'] = pd.to_datetime(df['date']).dt.date
                return df
            except (pd.errors.EmptyDataError, IOError):
                pass
        return pd.DataFrame(columns=self.COLUMNS)

    def _save(self):
        """Persist aggregates to CSV"""
        self.df.to_csv(self.filepath, index=False)

    def upsert_batch(self, rows: list[dict]):
        """Batch insert/update multiple rows"""
        if not rows:
            return

        new_df = pd.DataFrame(rows)
        new_df['date'] = pd.to_datetime(new_df['date']).dt.date

        if self.df.empty:
            self.df = new_df
        else:
            combined = pd.concat([self.df, new_df], ignore_index=True)
            self.df = combined.groupby(['date', 'pattern_id'], as_index=False).agg({
                'error_name': 'first',
                'count': 'sum',
                'unique_pids': 'max',
                'signature': 'first'
            })

        self._save()

    def query_by_date_range(self, start: date, end: date) -> pd.DataFrame:
        """Query aggregates within date range"""
        if self.df.empty:
            return pd.DataFrame()

        mask = (self.df['date'] >= start) & (self.df['date'] <= end)
        return self.df[mask].copy()

    def query_by_pattern(self, pattern_id: str,
                         start: date|None = None,
                         end: date|None = None) -> pd.DataFrame:
        """Query specific pattern within optional date range"""
        if self.df.empty:
            return pd.DataFrame()

        mask = self.df['pattern_id'] == pattern_id
        if start:
            mask &= (self.df['date'] >= start)
        if end:
            mask &= (self.df['date'] <= end)

        return self.df[mask].copy()

    def get_total_errors(self, start: date, end: date) -> int:
        """Get total error count in date range"""
        df = self.query_by_date_range(start, end)
        return df['count'].sum() if not df.empty else 0

    def get_daily_trend(self, pattern_id: str|None = None,
                        start: date|None = None,
                        end: date|None = None) -> pd.DataFrame:
        """Get daily trend for all patterns or specific pattern"""
        df = self.df.copy()

        if df.empty:
            return pd.DataFrame()

        if pattern_id:
            df = df[df['pattern_id'] == pattern_id]
        if start:
            df = df[df['date'] >= start]
        if end:
            df = df[df['date'] <= end]

        return df.sort_values('date')[['date', 'pattern_id', 'error_name', 'count']]

    def get_row_count(self) -> int:
        """Get total number of rows"""
        return len(self.df)


    def get_date_range(self) -> tuple[date | None, date | None]:
        """
        Get the earliest and latest dates that have data in aggregates.

        Returns:
            (min_date, max_date) as date objects, or (None, None) if empty
        """
        if self.df.empty:
            return None, None

        min_date = self.df['date'].min()
        max_date = self.df['date'].max()
        return min_date, max_date


class ProcessingState:
    """
    Tracks what has been processed in the log file
    Prevents re-processing the same entries
    """

    def __init__(self, filepath: Path):
        self.filepath = filepath
        self.state: dict = self._load()
        self.filepath.parent.mkdir(parents=True, exist_ok=True)

    def _load(self) -> dict:
        """Load state from JSON"""
        if self.filepath.exists():
            try:
                with open(self.filepath, 'r', encoding='utf-8') as f:
                    return json.load(f)
            except (json.JSONDecodeError, IOError):
                pass
        return {}

    def _save(self):
        """Persist state to JSON"""
        with open(self.filepath, 'w', encoding='utf-8') as f:
            json.dump(self.state, f, indent=2)

    def get_file_state(self, filepath: str) -> dict:
        """Get processing state for a specific file"""
        return self.state.get(filepath, {
            'last_processed_byte': 0,
            'last_processed_line': 0,
            'last_processed_timestamp': None,
            'total_entries_processed': 0
        })

    def update_file_state(self, filepath: str, byte_offset: int,
                          line_count: int, entry_count: int,
                          last_timestamp: str|None = None):
        """Update processing state for a file"""
        self.state[filepath] = {
            'last_processed_byte': byte_offset,
            'last_processed_line': line_count,
            'last_processed_timestamp': last_timestamp,
            'total_entries_processed': entry_count,
            'updated_at': datetime.now().isoformat()
        }
        self._save()

    def get_total_processed(self) -> int:
        """Get total entries processed across all files"""
        return sum(s.get('total_entries_processed', 0) for s in self.state.values())


class SlowLogAnalytics:
    """
    Main Analytics Engine
    Each unique stack trace = one error type (no categorization)
    Accept optional file paths to support multi-file isolation
    """

    ENTRY_HEADER_RE = re.compile(
        r'\[(?P<timestamp>[^\]]+)\]\s+\[pool\s+(?P<pool>[^\]]+)\]\s+pid\s+(?P<pid>\d+)'
    )
    STACK_LINE_RE = re.compile(
        r'\[0x[0-9a-f]+\]\s+(?P<function>\S+)\(\)\s+(?P<file>.+?):(?P<line>\d+)'
    )

    def __init__(self,
                 patterns_file: Path = PATTERNS_FILE,
                 aggregates_file: Path = AGGREGATES_FILE,
                 state_file: Path = STATE_FILE):

        self.patterns_file = patterns_file
        self.aggregates_file = aggregates_file
        self.state_file = state_file

        # ✅ Ensure parent directory exists BEFORE initializing components
        self.patterns_file.parent.mkdir(parents=True, exist_ok=True)

        self.registry = PatternRegistry(self.patterns_file)
        self.aggregates = DailyAggregateStore(self.aggregates_file)
        self.state = ProcessingState(self.state_file)

        # Store reference to current log file (for state tracking)
        self.log_file = None

    def _normalize_stack(self, stack_text: str) -> str:
        """Create normalized stack signature (ignore memory addresses)"""
        lines = []
        for line in stack_text.strip().split('\n'):
            line = line.strip()
            if not line:
                continue
            match = self.STACK_LINE_RE.match(line)
            if match:
                sig = f"{match.group('function')}() {match.group('file')}:{match.group('line')}"
                lines.append(sig)
        return '\n'.join(lines)

    def parse_new_entries(self, filepath: Path) -> list[dict]:
        """
        Parse only NEW entries from log file (incremental)
        Uses state tracking to skip already processed content
        """
        filepath_str = str(filepath.absolute())
        file_state = self.state.get_file_state(filepath_str)
        start_byte = file_state['last_processed_byte']

        if not filepath.exists():
            return []

        file_size = filepath.stat().st_size
        if file_size <= start_byte:
            return []  # No new content

        entries = []
        line_count = file_state['last_processed_line']
        last_timestamp = file_state['last_processed_timestamp']

        with open(filepath, 'r', encoding='utf-8', errors='ignore') as f:
            f.seek(start_byte)
            content = f.read()

        # Split into entries
        raw_entries = re.split(r'\n\s*\n', content)

        for raw in raw_entries:
            raw = raw.strip()
            if not raw:
                line_count += raw.count('\n') + 1
                continue

            header_match = self.ENTRY_HEADER_RE.search(raw)
            if not header_match:
                line_count += raw.count('\n') + 1
                continue

            header = header_match.groupdict()

            stack_start = raw.find('script_filename')
            if stack_start == -1:
                line_count += raw.count('\n') + 1
                continue

            lines = raw[stack_start:].split('\n')
            stack_lines = [l for l in lines[1:] if l.strip().startswith('[0x')]
            stack_text = '\n'.join(stack_lines)

            signature = self._normalize_stack(stack_text)
            if not signature:
                line_count += raw.count('\n') + 1
                continue

            pattern_id, pattern, is_new = self.registry.get_or_create_pattern(signature)

            try:
                ts = datetime.strptime(header['timestamp'], '%d-%b-%Y %H:%M:%S')
            except ValueError:
                line_count += raw.count('\n') + 1
                continue

            entries.append({
                'date': ts.date(),
                'timestamp': ts,
                'pid': int(header['pid']),
                'pattern_id': pattern_id,
                'error_name': pattern['error_name'],
                'signature': signature
            })

            line_count += raw.count('\n') + 1
            last_timestamp = header['timestamp']

        # Update state
        if entries:
            new_byte_offset = file_size
            total_processed = file_state['total_entries_processed'] + len(entries)
            self.state.update_file_state(
                filepath_str,
                new_byte_offset,
                line_count,
                total_processed,
                last_timestamp
            )

        return entries

    def ingest_new_logs(self, filepath: Path) -> dict:
        """
        Ingest only new log entries and update aggregates

        Returns:
            Summary dict with ingestion stats
        """
        self.log_file = filepath # Track which log file we're processing

        with FileLocker(filepath):
            entries = self.parse_new_entries(filepath)

        if not entries:
            return {
                'new_entries': 0,
                'new_patterns': 0,
                'rows_updated': 0,
                'total_patterns': self.registry.get_pattern_count(),
                'total_rows': self.aggregates.get_row_count(),
                'total_processed': self.state.get_total_processed(),
                'message': 'No new entries to process'
            }

        # Group by (date, pattern_id)
        groups = {}
        new_patterns = 0
        for entry in entries:
            key = (entry['date'], entry['pattern_id'])
            if key not in groups:
                groups[key] = {
                    'date': entry['date'],
                    'pattern_id': entry['pattern_id'],
                    'error_name': entry['error_name'],
                    'count': 0,
                    'pids': set(),
                    'signature': entry['signature']
                }
                # Check if this is a new pattern (never seen before)
                pattern_info = self.registry.get_pattern(entry['pattern_id'])
                if pattern_info and pattern_info['total_occurrences'] == 0:
                    new_patterns += 1
            groups[key]['count'] += 1
            groups[key]['pids'].add(entry['pid'])

        # Prepare rows for batch upsert
        rows = []
        for key, group in groups.items():
            rows.append({
                'date': group['date'],
                'pattern_id': group['pattern_id'],
                'error_name': group['error_name'],
                'count': group['count'],
                'unique_pids': len(group['pids']),
                'signature': group['signature']
            })

            # Update pattern registry stats
            date_vals = [e['timestamp'] for e in entries
                         if e['pattern_id'] == group['pattern_id']]
            self.registry.update_pattern_stats(
                group['pattern_id'],
                group['count'],
                min(date_vals),
                max(date_vals)
            )

        # Batch update aggregates
        self.aggregates.upsert_batch(rows)

        return {
            'new_entries': len(entries),
            'new_patterns': new_patterns,
            'rows_updated': len(rows),
            'total_patterns': self.registry.get_pattern_count(),
            'total_rows': self.aggregates.get_row_count(),
            'total_processed': self.state.get_total_processed()
        }

    def query_total_errors(self, start: str, end: str) -> int:
        """Get total errors in date range"""
        start_date = datetime.strptime(start, '%Y-%m-%d').date()
        end_date = datetime.strptime(end, '%Y-%m-%d').date()
        return self.aggregates.get_total_errors(start_date, end_date)

    def query_daily_trend(self, pattern_id: str|None = None,
                          start: str|None = None,
                          end: str|None = None) -> pd.DataFrame:
        """Get daily trend"""
        start_date = datetime.strptime(start, '%Y-%m-%d').date() if start else None
        end_date = datetime.strptime(end, '%Y-%m-%d').date() if end else None
        return self.aggregates.get_daily_trend(pattern_id, start_date, end_date)

    def get_pattern_info(self, pattern_id: str) -> dict|None:
        """Get pattern metadata"""
        return self.registry.get_pattern(pattern_id)

    def get_all_patterns(self) -> list[dict]:
        """Get all pattern metadata"""
        return self.registry.get_all_patterns()

    def print_summary(self, start: str|None = None, end: str|None = None):
        """Print human-readable summary"""
        print("\n" + "=" * 80)
        print("PHP-FPM SLOW LOG ANALYTICS SUMMARY")
        print("=" * 80)

        if start and end:
            start_date = datetime.strptime(start, '%Y-%m-%d').date()
            end_date = datetime.strptime(end, '%Y-%m-%d').date()
            total = self.query_total_errors(start, end)
            print(f"\nDate Range: {start} to {end}")
            print(f"Total Errors: {total}")

            print("\n" + "-" * 80)
            print("ERROR TYPES (by occurrence count):")
            print("-" * 80)
            trend_df = self.query_daily_trend(start=start, end=end)
            if not trend_df.empty:
                top = trend_df.groupby('pattern_id').agg({
                    'error_name': 'first',
                    'count': 'sum'
                }).sort_values('count', ascending=False).head(20)

                for pattern_id, row in top.iterrows():
                    print(f"  {row['error_name']:<50} {row['count']:>6}")
        else:
            print(f"\nTotal Unique Error Types: {self.registry.get_pattern_count()}")
            print(f"Total Aggregate Rows: {self.aggregates.get_row_count()}")
            print(f"Total Entries Processed: {self.state.get_total_processed()}")

        print("\n" + "=" * 80)


# ========================
# CLI Entry Point
# ========================
if __name__ == '__main__':
    import sys
    from config import LOG_FILE, PATTERNS_FILE, AGGREGATES_FILE, STATE_FILE

    analytics = SlowLogAnalytics()

    if len(sys.argv) < 2:
        print("Usage:")
        print("  python analytics.py ingest              # Ingest new project_logs from default file")
        print("  python analytics.py ingest <log_file>   # Ingest from specific file")
        print("  python analytics.py summary [start] [end] # Show summary")
        print("  python analytics.py patterns            # List all error types")
        print("  python analytics.py status              # Show processing status")
        sys.exit(1)

    command = sys.argv[1]

    if command == 'ingest':
        log_file = Path(sys.argv[2]) if len(sys.argv) > 2 else LOG_FILE
        print(f"🔍 Checking for new entries in {log_file} ...")
        stats = analytics.ingest_new_logs(log_file)
        print("\n" + "=" * 80)
        print("INGESTION COMPLETE")
        print("=" * 80)
        for key, value in stats.items():
            print(f"  {key:<35} {value}")
        print("=" * 80)

    elif command == 'summary':
        start = sys.argv[2] if len(sys.argv) > 2 else None
        end = sys.argv[3] if len(sys.argv) > 3 else None
        analytics.print_summary(start, end)

    elif command == 'patterns':
        patterns = analytics.get_all_patterns()
        print(f"\nTotal Error Types: {len(patterns)}\n")
        for p in sorted(patterns, key=lambda x: x['total_occurrences'], reverse=True):
            print(f"  {p['error_name']:<50} {p['total_occurrences']:>6}")

    elif command == 'status':
        print("\n" + "=" * 80)
        print("PROCESSING STATUS")
        print("=" * 80)
        print(f"Total Error Types: {analytics.registry.get_pattern_count()}")
        print(f"Total Aggregate Rows: {analytics.aggregates.get_row_count()}")
        print(f"Total Entries Processed: {analytics.state.get_total_processed()}")
        print("\nFile States:")
        for filepath, state in analytics.state.state.items():
            print(f"  {filepath}")
            print(f"    Last Byte: {state.get('last_processed_byte', 0)}")
            print(f"    Entries: {state.get('total_entries_processed', 0)}")
            print(f"    Updated: {state.get('updated_at', 'N/A')}")

    else:
        print(f"Unknown command: {command}")
        sys.exit(1)