# ============= IMPORT DEPENDENCIES =============
# ------------- import logging and set it up -------------
import logging
import os
from pathlib import Path
logging.getLogger('matplotlib.category').setLevel(logging.WARNING)
from dotenv import load_dotenv
# ------------- import matplotlib and set it up -------------
import matplotlib
matplotlib.use('Agg')  # Use Agg backend (file output only, no GUI)
import matplotlib.pyplot as plt
import matplotlib.font_manager as fm
def setup_matplotlib_font():
    """
    Dynamically select the best available Chinese font.
    Works on Windows, Linux, and Docker without code changes.
    """
    # Priority order: Try specific Chinese fonts first, then generic fallbacks
    font_priority = [
        # 🐧 Linux / Docker (fonts-noto-cjk)
        'Noto Sans CJK SC',
        'Noto Sans CJK',
        'WenQuanYi Micro Hei',
        'WenQuanYi Zen Hei',
        # 🪟 Windows
        'Microsoft YaHei',
        'Microsoft YaHei UI',
        'SimHei',
        'SimSun',
        # 🍎 macOS
        'PingFang SC',
        'STHeiti',
        'Arial Unicode MS',
        # 🌍 Universal Fallbacks (won't crash, but Chinese may show as □)
        'DejaVu Sans',
        'Arial',
        'sans-serif',
    ]

    selected_font = 'sans-serif'  # Default fallback

    try:
        # Get all installed font names (this is the key to cross-platform support)
        available_fonts = {f.name for f in fm.fontManager.ttflist}
        # Select the first font from our priority list that actually exists
        for font in font_priority:
            if font in available_fonts:
                selected_font = font
                break
    except Exception as e:
        logging.warning(f"⚠️ 检测字体失败: {e}, 使用备用字体")
    # Apply Matplotlib settings
    plt.rcParams['font.sans-serif'] = [selected_font, 'sans-serif']
    plt.rcParams['axes.unicode_minus'] = False  # Fix minus sign display
    # Log which font was selected (Critical for debugging!)
    logging.info(f"🔤 Matplotlib 选择字体: '{selected_font}'")
setup_matplotlib_font()
# ------------- import other dependencies -------------
import gradio as gr
from datetime import datetime, timedelta
import pandas as pd
from functionals.analytics import SlowLogAnalytics
from functionals.config import get_staging_paths, POLL_INTERVAL_SECONDS, DAYS_THRESHOLD
from functionals.log_utils import logger_analytics

# ============= PROJECT LOGIC =============
# ------------- Initialize analytics engine -------------
analytics = SlowLogAnalytics()

# ------------- Functions -------------
# Global cache to reuse analytics instances (avoid re-parsing same file)
_analytics_cache: dict[str, SlowLogAnalytics] = {}

load_dotenv()
# LOG_DIR = "E:/Li_Tuo_work/source_data" #for non-docker directly deployment
LOG_DIR = Path(os.getenv('LOG_DIR', '/app/project_logs'))

def get_available_log_files():
    """Scan LOG_DIR for .log files, return sorted list of Paths"""
    if not LOG_DIR.exists():
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        return []

    # Get all .log files, sorted by name (case-insensitive)
    log_files = sorted(
        [f for f in LOG_DIR.glob('*') if f.is_file()],
        key=lambda x: x.name.lower()
    )
    return log_files

def get_analytics_for_file(log_file: Path) -> SlowLogAnalytics:
    """
    Get or create analytics instance for a specific log file.
    Uses file-specific staging paths for isolation.
    """
    # Use absolute path as cache key
    cache_key = str(log_file.absolute())

    if cache_key in _analytics_cache:
        return _analytics_cache[cache_key]

    # Generate file-specific staging paths
    staging_paths = get_staging_paths(log_file)

    logger_analytics.info(f"🆕 创建新分析实例: {log_file.name}")
    logger_analytics.info(f"   📁 Patterns: {staging_paths['patterns'].name}")
    logger_analytics.info(f"   📊 Aggregates: {staging_paths['aggregates'].name}")
    logger_analytics.info(f"   🧠 State: {staging_paths['state'].name}")

    # Create analytics with isolated paths
    analytics = SlowLogAnalytics(
        patterns_file=staging_paths['patterns'],
        aggregates_file=staging_paths['aggregates'],
        state_file=staging_paths['state']
    )

    # Cache it
    _analytics_cache[cache_key] = analytics
    return analytics


def initialize_analytics(log_file: Path, clear_on_start: bool = False):
    """
    Initialize analytics by ingesting project_logs from LOG_FILE.
    Uses isolated staging files per log file.
    """
    global analytics  # ✅ Still use global for current active file

    old_file = getattr(analytics, 'log_file', None)
    logger_analytics.info(f"🔄 准备切换文件: {old_file.name if old_file else '无'} → {log_file.name}")

    # Get analytics instance for this file (creates if needed)
    analytics = get_analytics_for_file(log_file)

    # ✅ CRITICAL FIX: Explicitly set log_file attribute AFTER switching
    analytics.log_file = log_file

    # ✅ 记录切换后的状态
    new_file = getattr(analytics, 'log_file', None)
    logger_analytics.info(f"✅ 切换完成 - 当前 analytics.log_file: {new_file.name if new_file else '无'}")

    # ✅ Clear data files if requested
    if clear_on_start:
        try:
            staging_paths = get_staging_paths(log_file)
            for filepath in staging_paths.values():
                if filepath.exists():
                    filepath.unlink()
                    logger_analytics.info(f"🗑️ 已清除旧数据: {filepath.name}")
        except Exception as e:
            logger_analytics.warning(f"⚠️ 清除数据文件失败: {e}")

    try:
        stats = analytics.ingest_new_logs(log_file)
        analytics.log_file = log_file
        logger_analytics.info(f"✅ 初始化完成: 已处理{stats['new_entries']}条记录")
    except Exception as e:
        logger_analytics.error(f"⚠️ 初始化警告: {e}")


def get_default_dates():
    """
    Get default date range based on available data.
    Falls back to last 30 days if no data exists yet.
    """
    # Try to get actual date range from aggregates
    min_date, max_date = analytics.aggregates.get_date_range()

    if min_date and max_date:
        # Use actual data range
        return min_date.strftime('%Y-%m-%d'), max_date.strftime('%Y-%m-%d')
    else:
        # Fallback with SAFER date calculation
        now = datetime.now()
        default_end = now.strftime('%Y-%m-%d')
        default_start = (now - timedelta(days=30)).strftime('%Y-%m-%d')
        return default_start, default_end


def format_signature_for_display(signature: str) -> str:
    """
    Format signature with newlines for Markdown display.
    Uses <br> for line breaks and wraps in code block for monospace font.
    """
    if not signature:
        return "无"
    return f"```\n{signature}\n```"


def get_error_types_list():
    try:
        patterns = analytics.get_all_patterns()
        choices = ["全部错误"]  # ✅ ALWAYS start with safe default

        if patterns:
            choices += [
                f"{p['error_name']} ({p['pattern_id'][:8]}...)"
                for p in sorted(patterns, key=lambda x: x['total_occurrences'], reverse=True)
            ]
        return choices
    except Exception as e:
        logger_analytics.error(f"⚠️ 加载错误类别失败: {e}")
        return ["全部错误"]  # ✅ Fallback


def get_pattern_ids_from_selection(selections):
    """
    Extract pattern_ids from dropdown selections (supports multi-select + search)
    """
    # Handle None or convert string to list
    if selections is None:
        return None
    if isinstance(selections, str):
        selections = [selections]
    if not selections:
        return None

    # Handle "全部错误" special case
    if selections == ["全部错误"]:
        return None
    selections = [s for s in selections if s != "全部错误"]
    if not selections:
        return None

    # Extract pattern_ids
    pattern_ids = []
    all_patterns = analytics.get_all_patterns()

    for selection in selections:
        try:
            # Extract short_id: "error_name (abc123...)" → "abc123"
            if '(' in selection and ')' in selection:
                short_id = selection.split('(')[-1].split(')')[0].strip()

                # ✅ FIX: Remove trailing "..." if present (from display format)
                if short_id.endswith('...'):
                    short_id = short_id[:-3]

                # ✅ Also ensure we only use first 8 chars (defensive)
                short_id = short_id[:8]

                # Match by startswith
                for p in all_patterns:
                    if p['pattern_id'].startswith(short_id):
                        pattern_ids.append(p['pattern_id'])
                        break
        except Exception as e:
            logger_analytics.error(f"处理以下选择报错 '{selection}': {e}")
            pass

    return pattern_ids if pattern_ids else None


def create_trend_chart(chart_data, error_type_name="全部错误", aggregation='daily'):
    """
    Create matplotlib line chart with smart date aggregation

    Args:
        chart_data: List of (date_str, count) tuples
        error_type_name: Title for the chart
        aggregation: 'daily' or 'monthly' - controls x-axis formatting
    """
    # ✅ Close any previous figures to prevent memory leak
    plt.close('all')

    if not chart_data or len(chart_data) == 0:
        fig, ax = plt.subplots(figsize=(10, 5))
        ax.text(0.5, 0.5, '无法获取源数据', ha='center', va='center', transform=ax.transAxes)
        ax.axis('off')
        return fig

    df = pd.DataFrame(chart_data, columns=['date', 'count'])

    # ✅ Convert date strings to datetime for proper formatting
    df['date_dt'] = pd.to_datetime(df['date'])

    # ✅ Monthly aggregation: format x-axis as YYYY-MM
    if aggregation == 'monthly':
        df['date_label'] = df['date_dt'].dt.strftime('%Y-%m')
    else:
        # Daily: show full date but limit labels if too many
        df['date_label'] = df['date_dt'].dt.strftime('%Y-%m-%d')

    fig, ax = plt.subplots(figsize=(10, 5))
    ax.plot(df['date_dt'], df['count'], marker='o', linewidth=2, markersize=6, color='#3498db')
    ax.fill_between(df['date_dt'], df['count'], alpha=0.3, color='#3498db')
    ax.set_xlabel('日期', fontsize=12)
    ax.set_ylabel('错误数量', fontsize=12)

    # ✅ Smart title based on aggregation
    if aggregation == 'monthly':
        title = f'错误月趋势 - {error_type_name}' if error_type_name != '全部错误' else '错误月趋势 - 全部错误'
    else:
        title = f'错误日趋势 - {error_type_name}' if error_type_name != '全部错误' else '错误日趋势 - 全部错误'
    ax.set_title(title, fontsize=14, fontweight='bold')

    ax.grid(True, alpha=0.3)

    # ✅ Smart x-axis formatting
    if aggregation == 'monthly':
        # Show month labels, rotate for readability
        ax.set_xticks(df['date_dt'])
        ax.set_xticklabels(df['date_label'], rotation=45, ha='right', fontsize=10)
    else:
        # Daily: auto-rotate, show fewer labels if crowded
        if len(df) > 18:
            # Show every Nth label to avoid crowding
            step = max(1, len(df) // 18)
            ax.set_xticks(df['date_dt'][::step])
            ax.set_xticklabels(df['date_label'][::step], rotation=45, ha='right', fontsize=9)
        else:
            plt.xticks(rotation=45, ha='right')

    plt.tight_layout()
    return fig


def update_dashboard(start_date, end_date, error_type_selection, top_n = 20):
    """
    Main dashboard update function
    Returns: total_count, top5_table, trend_chart, error_detail
    """
    # Validate top_n
    try:
        top_n = int(top_n) if top_n is not None else 20
        top_n = max(1, top_n)
    except (ValueError, TypeError):
        top_n = 20

    # Validate dates
    try:
        start = datetime.strptime(start_date, '%Y-%m-%d').date()
        end = datetime.strptime(end_date, '%Y-%m-%d').date()
    except:
        fig, ax = plt.subplots(figsize=(10, 5))
        ax.text(0.5, 0.5, '⚠️ 日期格式无效。请使用 YYYY-MM-DD', ha='center', va='center', transform=ax.transAxes)
        ax.axis('off')
        return 0, [], fig, "⚠️ 日期格式无效。请使用 YYYY-MM-DD"

    if start > end:
        # Return empty valid outputs instead of error chart
        empty_fig, ax = plt.subplots(figsize=(10, 5))
        ax.text(0.5, 0.5, '⚠️ 日期范围无效', ha='center', va='center')
        ax.axis('off')
        plt.close(empty_fig)
        return 0, 0, [], empty_fig, "⚠️ 开始日期不能晚于结束日期"

    # Get pattern_ids from selection
    pattern_ids = get_pattern_ids_from_selection(error_type_selection)

    try:
        # Get trend data based on selection
        if pattern_ids:
            # ✅ Multiple specific error types selected
            trend_dfs = []
            total_errors = 0
            error_names = []
            pattern_info_map = {}  # Store pattern info for signature lookup

            for pattern_id in pattern_ids:
                trend_df = analytics.query_daily_trend(
                    pattern_id=pattern_id,
                    start=start_date,
                    end=end_date
                )
                if not trend_df.empty:
                    trend_dfs.append(trend_df)
                    total_errors += int(trend_df['count'].sum())

                    pattern = analytics.get_pattern_info(pattern_id)
                    if pattern:
                        error_names.append(pattern['error_name'])
                        pattern_info_map[pattern_id] = pattern

            # Combine all selected patterns' data
            if trend_dfs:
                trend_df = pd.concat(trend_dfs, ignore_index=True)
                # Group by date and sum counts
                trend_df = trend_df.groupby('date').agg({
                    'count': 'sum',
                    'pattern_id': 'first',
                    'error_name': 'first'
                }).reset_index()
            else:
                trend_df = pd.DataFrame()
            error_type_count = len(pattern_ids)

            # ✅ Build error detail - show ALL selected error names (no truncation)
            if len(error_names) > 0:
                error_names_display = '<br>'.join(error_names)
            else:
                error_names_display = "未知"

            # ✅ Build error detail - show signature ONLY if exactly 1 error selected
            if len(pattern_ids) == 1 and pattern_ids[0] in pattern_info_map:
                single_pattern = pattern_info_map[pattern_ids[0]]
                signature_display = format_signature_for_display(single_pattern.get('signature', ''))
                error_detail = f"""
**当前显示:** 

{error_names_display}

**选中错误种类数:** {len(pattern_ids)}

**日期范围:** {start_date} 到 {end_date}

**总错误数:** {total_errors}

**Pattern ID:** `{single_pattern.get('pattern_id', '未知')}`

**历史总共出现次数:** {single_pattern.get('total_occurrences', 0)}

**首次出现:** {single_pattern.get('first_seen', '无')}

**最后出现:** {single_pattern.get('last_seen', '无')}

**完整调用栈:**

{signature_display}
"""
            else:
                # Multiple errors selected - no signature
                error_detail = f"""
**当前显示:** 

{error_names_display}

**选中错误种类数:** {len(pattern_ids)}

**日期范围:** {start_date} 到 {end_date}

**总错误数:** {total_errors}
"""
        else:
            # ✅ "全部错误" selected - show everything
            total_errors = analytics.query_total_errors(start_date, end_date)
            trend_df = analytics.query_daily_trend(start=start_date, end=end_date)
            error_type_count = trend_df['pattern_id'].nunique() if not trend_df.empty else 0
            error_detail = f"""
**当前显示:** 全部错误

**日期范围:** {start_date} 到 {end_date}

**所选日期内的错误种类:** {trend_df['pattern_id'].nunique() if not trend_df.empty else 0}

**全部错误:** {total_errors}
"""
        # ✅ Get top n error types
        if not trend_df.empty and not pattern_ids:
            top5 = trend_df.groupby('pattern_id').agg({
                'error_name': 'first',
                'count': 'sum'
            }).sort_values('count', ascending=False).head(top_n)

            top5_data = []
            for rank, (pid, row) in enumerate(top5.iterrows(), start=1):  # 👈 Added rank counter
                top5_data.append([
                    rank,  # 👈 Ranking column
                    row['error_name'],
                    int(row['count']),
                    f"{(row['count'] / total_errors * 100):.1f}%" if total_errors > 0 else "0%"
                ])
        elif not trend_df.empty and pattern_ids:
            # Viewing specific errors - show ALL selected errors (no "等 X 个错误")
            # Get individual counts for each selected error
            top5_data = []
            for pattern_id in pattern_ids:
                pattern = analytics.get_pattern_info(pattern_id)
                if pattern:
                    # Query count for this specific pattern in date range
                    single_trend = analytics.query_daily_trend(
                        pattern_id=pattern_id,
                        start=start_date,
                        end=end_date
                    )
                    count = int(single_trend['count'].sum()) if not single_trend.empty else 0
                    percentage = f"{(count / total_errors * 100):.1f}%" if total_errors > 0 else "0%"
                    top5_data.append([
                        pattern['error_name'],
                        count,
                        percentage
                    ])

            # Sort by count descending
            top5_data.sort(key=lambda x: x[1], reverse=True)
            top5_data = top5_data[:top_n]
            top5_data = [[rank] + row for rank, row in enumerate(top5_data, start=1)]
        else:
            top5_data = []

        # ✅ SMART AGGREGATION: Daily vs Monthly based on data density
        # Count unique dates that actually have error data
        if not trend_df.empty:
            unique_error_dates = trend_df['date'].nunique()
        else:
            unique_error_dates = 0

        # Decide aggregation level
        if unique_error_dates >= DAYS_THRESHOLD:
            aggregation = 'monthly'

            # ✅ Aggregate trend_df to monthly level
            if not trend_df.empty:
                # Convert date to year-month string for grouping
                trend_df['year_month'] = trend_df['date'].apply(lambda d: d.strftime('%Y-%m'))
                # Group by year_month and sum counts
                if pattern_ids:
                    # Multiple errors selected: preserve pattern info for detail display
                    trend_df = trend_df.groupby(['year_month', 'pattern_id', 'error_name'], as_index=False).agg({
                        'count': 'sum'
                    })
                else:
                    # All errors: just aggregate by date
                    trend_df = trend_df.groupby('year_month', as_index=False).agg({
                        'count': 'sum',
                        'pattern_id': 'first',  # Keep one for compatibility
                        'error_name': 'first'
                    })

                # Convert year_month back to date object for chart compatibility
                # Use first day of month as representative date
                trend_df['date'] = trend_df['year_month'].apply(
                    lambda ym: datetime.strptime(ym + '-01', '%Y-%m-%d').date()
                )
                trend_df = trend_df.drop(columns=['year_month'])
        else:
            aggregation = 'daily'

        # Create trend chart data - aggregate by date
        if not trend_df.empty:
            daily_data = trend_df.groupby('date')['count'].sum().reset_index()
            daily_data = daily_data.sort_values('date')

            chart_data = list(zip(
                daily_data['date'].astype(str).tolist(),
                daily_data['count'].tolist()
            ))
        else:
            chart_data = []

        # Create matplotlib chart
        trend_chart = create_trend_chart(
            chart_data,
            error_names_display if pattern_ids else "全部错误",
            aggregation
        )

        return (
            total_errors,
            error_type_count,
            top5_data,
            trend_chart,
            error_detail
        )

    except Exception as e:
        import traceback
        error_msg = f"❌ **报错:** {str(e)}\n\n```\n{traceback.format_exc()}\n```"
        fig, ax = plt.subplots(figsize=(12, 5))
        ax.text(0.5, 0.5, f'❌ 报错：{str(e)}', ha='center', va='center', transform=ax.transAxes)
        ax.axis('off')
        return 0, 0, [], fig, error_msg


def refresh_error_types():
    """Refresh error types dropdown, preserve current selection if possible"""
    new_choices = get_error_types_list()
    # Always include "全部错误" as safe fallback
    if "全部错误" not in new_choices:
        new_choices.insert(0, "全部错误")
    return gr.update(choices=new_choices, value=["全部错误"])


# Function for 2 kinds of refreshes
def do_refresh(start_date, end_date, error_type_selections, source="manual", top_n=20, log_file=None):
    """
    Internal refresh function with source tracking
    """
    global analytics

    current_analytics_file = getattr(analytics, 'log_file', None)
    logger_analytics.debug(f"🔄 do_refresh 调用 - 当前 analytics.log_file: {current_analytics_file}, 传入 log_file: {log_file}")

    # ✅ If log_file provided, switch to correct analytics instance FIRST
    if log_file:
        analytics = get_analytics_for_file(log_file)
        logger_analytics.debug(f"🔄 已切换到文件: {log_file.name}")

    # ✅ ALWAYS ingest new project_logs from current file (even on auto-refresh)
    # This ensures we pick up any new entries appended to the log file
    try:
        ingest_stats = analytics.ingest_new_logs(analytics.log_file if hasattr(analytics, 'log_file') else log_file)
    except Exception as e:
        logger_analytics.error(f"⚠️ 日志摄入失败: {e}")
        ingest_stats = {
            'new_entries': 0,
            'new_patterns': 0,
            'message': '摄入失败'
        }

    # ✅ Log ingestion results based on source
    if source == "auto":
        msg_text = "🔄 已自动更新"
    else:
        msg_text = "✅ 已手动更新"

    if ingest_stats['new_entries'] > 0:
        logger_analytics.info(f"{msg_text}: 已处理 {ingest_stats['new_entries']}条新记录")
        if ingest_stats.get('new_patterns', 0) > 0:
            logger_analytics.info(f"   ✨ 发现 {ingest_stats['new_patterns']}个新错误类型")
    else:
        logger_analytics.info(f"{msg_text}: 暂无新日志记录")

    # ✅ Update dashboard with current filters
    total, error_type_count, top5, chart, detail = update_dashboard(
        start_date, end_date, error_type_selections, top_n
    )

    # ✅ Auto-adjust date range if new data extends it
    min_date, max_date = analytics.aggregates.get_date_range()
    new_start_date = start_date
    new_end_date = end_date

    if min_date and max_date:
        try:
            current_start = datetime.strptime(start_date, '%Y-%m-%d').date()
            current_end = datetime.strptime(end_date, '%Y-%m-%d').date()
            if min_date < current_start or max_date > current_end:
                new_start_date = min_date.strftime('%Y-%m-%d')
                new_end_date = max_date.strftime('%Y-%m-%d')
        except ValueError:
            pass  # Keep current dates if parsing fails

    dropdown_update = refresh_error_types()

    # ✅ Return 8 values (matches outputs list in timer.tick and reload button)
    return (
        total,  # total_count
        error_type_count,  # error_type_count
        top5,  # top5_table
        chart,  # trend_plot
        detail,  # error_detail
        dropdown_update,
        new_start_date,  # start_date
        new_end_date  # end_date
    )

# Wrapper for manual refresh button
def manual_refresh(start_date, end_date, error_type_selection, top_n):
    """Called by manual refresh button"""
    return do_refresh(start_date, end_date, error_type_selection, source="manual", top_n=top_n)


# Wrapper for auto-refresh timer
def auto_refresh(start_date, end_date, error_type_selection, top_n):
    """Called by auto-refresh timer"""
    return do_refresh(start_date, end_date, error_type_selection, source="auto", top_n=top_n)


# ✅ Single demo.load that handles both initial data + JS
def on_app_load(start_date, end_date, error_type_selections, log_file=None):
    """Initialize analytics + update dashboard"""
    if log_file:
        initialize_analytics(log_file, clear_on_start=True)
    total, error_types, top5, chart, detail = update_dashboard(start_date, end_date, error_type_selections, top_n = 20)
    # ✅ Return only 5 values for initial load
    return total, error_types, top5, chart, detail, error_type_selections

# ------------- Build Gradio Interface -------------
default_start, default_end = get_default_dates()
available_logs = get_available_log_files()

# Helper to build dashboard content for a given log file
def build_tab_content(log_file: Path):
    """Returns a gr.Column with the full dashboard UI for one log file"""
    with gr.Column():
        with gr.Row():
            with gr.Column(scale=1):
                # === Date Range ===
                gr.Markdown("### 📅 日期范围")
                start_date = gr.DateTime(
                    label="📅 开始日期", value=default_start, include_time=False, type="string"
                )
                end_date = gr.DateTime(
                    label="📅 结束日期", value=default_end, include_time=False, type="string"
                )

                # === Error Type Filter ===
                gr.Markdown("### 🐛 错误种类")
                error_type_dropdown = gr.Dropdown(
                    label="选择错误种类(可多选)",
                    choices=get_error_types_list(),
                    value=["全部错误"],
                    multiselect=True,
                    interactive=True,
                    info="输入关键词搜索",
                    filterable=True,
                    allow_custom_value=True
                )

                # === Refresh Button ===
                reload_data_btn = gr.Button("📥 刷新数据", variant="primary")

                # Auto-refresh hint
                time_interval = f"{int(POLL_INTERVAL_SECONDS / 60)}分钟" if POLL_INTERVAL_SECONDS % 60 == 0 else f"{int(POLL_INTERVAL_SECONDS / 60)}分{POLL_INTERVAL_SECONDS % 60}秒"
                gr.HTML(f'<div style="margin-top:8px;color:#888;font-size:12px">🔁 每{time_interval}自动刷新</div>')

            with gr.Column(scale=2):
                # === Metrics ===
                gr.Markdown("### 📈 总错误")
                with gr.Row():
                    total_count = gr.Number(label="总错误数量", value=0, interactive=False)
                    error_type_count = gr.Number(label="错误种类", value=0, interactive=False)

                gr.Markdown("### 🏆 错误种类排行")
                with gr.Row():
                    top_n_input = gr.Number(
                        label="最多的错误种类（输入任意正整数，默认20）", value=20, minimum=1, step=1, interactive=True,
                    )
                top5_table = gr.Dataframe(
                    headers=["", "错误种类", "数量", "占比"],
                    datatype=["number", "str", "number", "str"],
                    interactive=False, wrap=True, value=[]
                )

                gr.Markdown("### 📊 趋势图")
                trend_plot = gr.Plot(label="每日错误", show_label=False)
                gr.Markdown("### 📋 错误详情")
                error_detail = gr.Markdown("")

    return {
        "start_date": start_date,
        "end_date": end_date,
        "error_type_dropdown": error_type_dropdown,
        "reload_data_btn": reload_data_btn,
        "total_count": total_count,
        "error_type_count": error_type_count,
        "top_n_input": top_n_input,
        "top5_table": top5_table,
        "trend_plot": trend_plot,
        "error_detail": error_detail,
    }

def create_file_selector(max_buttons: int = 50):
    """
    Create a pool of pre-allocated file buttons (max_buttons).
    Only visible buttons will be shown based on actual file count.
    """
    with gr.Column(elem_classes="file-selector-container") as container:
        gr.Markdown("### 📁 选择日志文件")

        # ✅ 预创建 50 个按钮（全部初始隐藏）
        button_dict = {}
        with gr.Row(elem_classes="file-button-row", variant="compact"):
            for i in range(max_buttons):
                btn = gr.Button(
                    value="📄 Placeholder",
                    size="sm",
                    variant="secondary",
                    elem_classes="file-button",
                    scale=1,
                    visible=False  # 初始全部隐藏
                )
                button_dict[f"btn_{i}"] = btn

        # 刷新按钮
        with gr.Row(elem_classes="refresh-row"):
            refresh_files_btn = gr.Button("🔄 刷新文件列表",
                                          size="sm",
                                          variant="secondary",
                                          elem_classes="refresh-btn")

        return container, button_dict, refresh_files_btn

def refresh_file_list(current_log_file_state):
    """
    Refresh file list from directory.
    Returns updates for all pre-allocated buttons.
    """
    available_logs = get_available_log_files()

    if not available_logs:
        logger_analytics.warning("⚠️ 未找到任何日志文件")
        # 隐藏所有按钮
        button_updates = [gr.update(visible=False) for _ in range(50)]
        return (gr.update(value=None), *button_updates)

    # ✅ 关键修复：确保当前文件仍然存在
    current_file = None
    if current_log_file_state:
        try:
            current_file = Path(current_log_file_state)
            if current_file not in available_logs:
                current_file = None  # 文件已被删除
        except Exception as e:
            logger_analytics.warning(f"⚠️ 文件路径解析失败: {e}")
            current_file = None

    # 如果当前文件不存在，选择第一个文件
    if current_file is None and available_logs:
        current_file = available_logs[0]

    # 准备 50 个按钮的更新
    button_updates = []
    for i in range(50):
        if i < len(available_logs):
            log_file = available_logs[i]
            file_size_kb = log_file.stat().st_size // 1024
            max_fname_len = 26
            fname = log_file.name
            if len(fname) > max_fname_len:
                fname = fname[:max_fname_len - 1] + "…"
            btn_value = f"📄 {fname}\n({file_size_kb}KB)"

            # 高亮当前选中的文件
            variant = "primary" if log_file == current_file else "secondary"
            button_updates.append(gr.update(
                value=btn_value,
                variant=variant,
                visible=True
            ))
        else:
            # 隐藏多余的按钮
            button_updates.append(gr.update(visible=False))

    logger_analytics.info(f"🔄 刷新文件列表: 找到 {len(available_logs)} 个文件")
    return (gr.update(value=current_file), *button_updates)

def on_initial_load():
    """Initialize dashboard on app load with error handling"""
    logger_analytics.info("🔔 demo.load triggered - on_initial_load called")
    try:
        available_logs = get_available_log_files()  # ✅ Get fresh list

        if not available_logs:
            # No files available
            empty_fig, ax = plt.subplots(figsize=(10, 5))
            ax.text(0.5, 0.5, '⚠️ 未找到日志文件', ha='center', va='center', fontsize=14)
            ax.axis('off')
            plt.close(empty_fig)
            logger_analytics.info("❌ No project_logs found, returning empty state")
            return (
                gr.update(value=None),
                *[gr.update(visible=False) for _ in range(50)],
                gr.update(),  # start_date
                gr.update(),  # end_date
                0, 0, [], empty_fig, "⚠️ 未找到日志文件",
                gr.update(value=["全部错误"], choices=["全部错误"])
            )
        logger_analytics.info(f"📁 Found {len(available_logs)} log files")

        # ✅ Initialize analytics for the first file (DON'T rely on pre-call)
        initialize_analytics(available_logs[0], clear_on_start=False)
        logger_analytics.info("✅ Analytics initialized for first file")

        # Get fresh dates from initialized analytics
        default_start, default_end = get_default_dates()
        logger_analytics.info(f"📅 Date range: {default_start} to {default_end}")

        # Update dashboard
        total, error_type_count, top5, chart, detail = update_dashboard(
            default_start, default_end, ["全部错误"], 20
        )
        logger_analytics.info(f"📊 Dashboard updated: total={total}, types={error_type_count}, top5 rows={len(top5)}")
        logger_analytics.info(f"📈 Chart type: {type(chart)}, Detail length: {len(detail) if detail else 0}")

        # Build button updates
        button_updates = []
        for i, log in enumerate(available_logs[:50]):
            file_size_kb = log.stat().st_size // 1024
            fname = log.name
            if len(fname) > 26:
                fname = fname[:25] + "…"
            button_updates.append(gr.update(
                value=f"📄 {fname}\n({file_size_kb}KB)",
                variant="primary" if i == 0 else "secondary",
                visible=True
            ))

        # Hide remaining buttons
        for _ in range(50 - len(available_logs)):
            button_updates.append(gr.update(visible=False))

        logger_analytics.info(f"✅ 初始加载完成：{total}条错误记录")

        return (
            gr.update(value=available_logs[0]),
            *button_updates,
            gr.update(value=default_start),  # 👈 start_date
            gr.update(value=default_end),  # 👈 end_date
            total,
            error_type_count,
            top5,
            chart,
            detail,
            gr.update(value=["全部错误"], choices=get_error_types_list())
        )
    except Exception as e:
        import traceback
        logger_analytics.error(f"❌ 初始加载失败：{e}\n{traceback.format_exc()}")
        empty_fig, ax = plt.subplots(figsize=(10, 5))
        ax.text(0.5, 0.5, f'❌ 加载失败：{str(e)[:50]}', ha='center', va='center', fontsize=14)
        ax.axis('off')
        plt.close(empty_fig)
        return (
            gr.update(value=available_logs[0] if available_logs else None),
            *[gr.update(visible=False) for _ in range(50)],
            gr.update(),  # 👈 start_date
            gr.update(),  # 👈 end_date
            0, 0, [], empty_fig, f"❌ 加载失败：{str(e)[:100]}",
            gr.update(value=["全部错误"], choices=["全部错误"])
        )

# === Main Blocks ===
with gr.Blocks(title="PHP-FPM Slow Log 分析报表") as demo:
    gr.Markdown("# 📊 PHP-FPM Slow Log 分析报表\n检测分析 PHP-FPM slow log 错误")
    current_log_file = gr.State(value=available_logs[0] if available_logs else None)

    # ✅ 使用新的 create_file_selector（预创建50个按钮）


    # === File selector buttons ===
    if available_logs:
        file_container, file_buttons, refresh_files_btn = create_file_selector(max_buttons=50)
        # ✅ Add current file display RIGHT AFTER file selector
        current_file_name = available_logs[0].name if available_logs else "无文件"
    else:
        gr.Markdown("### ⚠️ 未找到任何日志文件...")
        file_buttons = {}

    # === Single dashboard (built once) ===
    dashboard_components = build_tab_content(available_logs[0]) if available_logs else None
    # === ADD THESE EVENT HANDLERS ===
    dashboard_components["start_date"].change(
        fn=lambda sd, ed, ets, tn, lf: update_dashboard(sd, ed, ets, tn),
        inputs=[
            dashboard_components["start_date"],
            dashboard_components["end_date"],
            dashboard_components["error_type_dropdown"],
            dashboard_components["top_n_input"],
            current_log_file
        ],
        outputs=[
            dashboard_components["total_count"],
            dashboard_components["error_type_count"],
            dashboard_components["top5_table"],
            dashboard_components["trend_plot"],
            dashboard_components["error_detail"]
        ]
    )
    dashboard_components["end_date"].change(
        fn=lambda sd, ed, ets, tn, lf: update_dashboard(sd, ed, ets, tn),
        inputs=[
            dashboard_components["start_date"],
            dashboard_components["end_date"],
            dashboard_components["error_type_dropdown"],
            dashboard_components["top_n_input"],
            current_log_file
        ],
        outputs=[
            dashboard_components["total_count"],
            dashboard_components["error_type_count"],
            dashboard_components["top5_table"],
            dashboard_components["trend_plot"],
            dashboard_components["error_detail"],
            # dashboard_components["error_type_dropdown"],
        ]
    )
    dashboard_components["error_type_dropdown"].change(
        fn=lambda sd, ed, ets, tn, lf: update_dashboard(sd, ed, ets, tn),
        inputs=[
            dashboard_components["start_date"],
            dashboard_components["end_date"],
            dashboard_components["error_type_dropdown"],
            dashboard_components["top_n_input"],
            current_log_file
        ],
        outputs=[
            dashboard_components["total_count"],
            dashboard_components["error_type_count"],
            dashboard_components["top5_table"],
            dashboard_components["trend_plot"],
            dashboard_components["error_detail"],
        ]
    )

    # 3. top_n_input.change handler
    dashboard_components["top_n_input"].change(
        fn=lambda sd, ed, ets, tn, lf: update_dashboard(sd, ed, ets, tn),
        inputs=[
            dashboard_components["start_date"],
            dashboard_components["end_date"],
            dashboard_components["error_type_dropdown"],
            dashboard_components["top_n_input"],
            current_log_file
        ],
        outputs=[
            dashboard_components["total_count"],
            dashboard_components["error_type_count"],
            dashboard_components["top5_table"],
            dashboard_components["trend_plot"],
            dashboard_components["error_detail"],
        ]
    )

    # 4. Auto-refresh timer handler
    timer = gr.Timer(value=POLL_INTERVAL_SECONDS, active=True)
    timer.tick(
        fn=lambda sd, ed, ets, tn, lf: do_refresh(
            sd, ed, ets, source="auto", top_n=tn, log_file=lf
        ),
        inputs=[
            dashboard_components["start_date"],
            dashboard_components["end_date"],
            dashboard_components["error_type_dropdown"],
            dashboard_components["top_n_input"],
            current_log_file
        ],
        outputs=[
            dashboard_components["total_count"],
            dashboard_components["error_type_count"],
            dashboard_components["top5_table"],
            dashboard_components["trend_plot"],
            dashboard_components["error_detail"],
            dashboard_components["error_type_dropdown"],
            dashboard_components["start_date"],
            dashboard_components["end_date"],
        ]
    )

    def create_file_click_handler(log_file: Path, all_log_files: list[Path]):
        """Factory that captures log_file value correctly for Gradio click handlers"""
        target_file = log_file

        def handler():
            logger_analytics.info(f"✅ BUTTON CLICKED: 切换到日志文件: {target_file.name}")
            try:
                # Re-init analytics for selected file
                initialize_analytics(target_file, clear_on_start=False)

                # Get fresh date range FROM THE NEW FILE'S DATA
                default_start, default_end = get_default_dates()

                # Update dashboard with new dates
                total, error_types, top5, chart, detail = update_dashboard(
                    default_start, default_end, ["全部错误"], top_n=20
                )
                # Prepare button variants
                button_updates = [
                    gr.update(variant="primary" if f == target_file else "secondary")
                    for f in all_log_files
                ]

                # Return ALL required outputs
                return (
                    gr.update(value=target_file),  # current_log_file state
                    gr.update(value=default_start),  # start_date
                    gr.update(value=default_end),  # end_date
                    total,  # total_count
                    error_types,  # error_type_count
                    top5,  # top5_table
                    chart,  # trend_plot
                    detail,  # error_detail
                    refresh_error_types(),  # ✅ Always use this helper
                    *button_updates  # All file buttons variants
                )
            except Exception as e:
                import traceback
                logger_analytics.error(f"❌ 切换文件时出错: {e}\n{traceback.format_exc()}")
                empty_fig, ax = plt.subplots(figsize=(10, 5))
                ax.text(0.5, 0.5, '❌ 切换失败', ha='center', va='center', fontsize=14)
                ax.axis('off')
                plt.close(empty_fig)

                button_updates = []
                for f in all_log_files:
                    if f == target_file:
                        button_updates.append(gr.update(variant="primary"))
                    else:
                        button_updates.append(gr.update(variant="secondary"))

                return (
                    gr.update(value=target_file),
                    gr.update(),
                    gr.update(),
                    0,
                    0,
                    [],
                    empty_fig,
                    f"❌ 文件切换失败: {str(e)[:80]}",
                    refresh_error_types(),  # ✅ Always use this helper
                    # f"### 📁 当前文件: `{target_file.name}` (❌ 切换失败)",
                    *button_updates
                )

        return handler

    refresh_files_btn.click(
        fn=refresh_file_list,
        inputs=[current_log_file],
        outputs=[current_log_file, *list(file_buttons.values())]
    )

    # ====== REPLACE THE EXISTING BUTTON BINDING LOOP WITH THIS ======
    # First, collect all button components in order for outputs
    all_buttons = [file_buttons[f"btn_{i}"] for i in range(50)]

    # 为每个实际存在的文件绑定点击事件
    for i, log_file in enumerate(available_logs):
        # 使用默认参数冻结 log_file 值（避免闭包问题）
        def create_handler(target_file_path=log_file.absolute()):
            def handler():
                current_available_logs = get_available_log_files()
                # 将路径字符串转换回 Path 对象
                try:
                    target_file = Path(target_file_path)
                except Exception as e:
                    logger_analytics.error(f"❌ 无效的文件路径: {target_file_path}, 错误: {e}")
                    return  # 返回空元组会导致错误，稍后处理

                # 验证目标文件仍在当前列表中
                if target_file not in current_available_logs:
                    logger_analytics.warning(f"⚠️ 目标文件已不存在: {target_file.name}")
                    # 尝试选择第一个可用文件
                    if current_available_logs:
                        target_file = current_available_logs[0]
                        logger_analytics.info(f"🔄 自动切换到第一个可用文件: {target_file.name}")
                    else:
                        # 无可用文件，返回错误状态
                        empty_fig, ax = plt.subplots(figsize=(10, 5))
                        ax.text(0.5, 0.5, '❌ 无可用日志文件', ha='center', va='center', fontsize=14)
                        ax.axis('off')
                        plt.close(empty_fig)
                        return (
                            gr.update(value=None),
                            gr.update(),
                            gr.update(),
                            0,
                            0,
                            [],
                            empty_fig,
                            "❌ 无可用日志文件",
                            gr.update(value=["全部错误"]),
                            *[gr.update(variant="secondary") for _ in range(50)]
                        )

                logger_analytics.info(f"✅ 切换到日志文件: {target_file.name}")
                try:
                    # 1. 初始化分析引擎
                    initialize_analytics(target_file, clear_on_start=False)

                    # 2. 获取新日期范围
                    default_start, default_end = get_default_dates()

                    # 3. 更新仪表盘
                    total, error_types, top5, chart, detail = update_dashboard(
                        default_start, default_end, ["全部错误"], top_n=20
                    )

                    # 4. 准备按钮变体更新（50个按钮）
                    button_updates = []
                    for j in range(50):
                        if j < len(available_logs):
                            f = available_logs[j]
                            variant = "primary" if f == target_file else "secondary"
                            button_updates.append(gr.update(variant=variant))
                        else:
                            button_updates.append(gr.update())  # 无变化

                    return (
                        gr.update(value=target_file),
                        gr.update(value=default_start),
                        gr.update(value=default_end),
                        total,
                        error_types,
                        top5,
                        chart,
                        detail,
                        refresh_error_types(),  # ✅ Always use this helper
                        *button_updates
                    )
                except Exception as e:
                    import traceback
                    logger_analytics.error(f"❌ 切换文件失败: {e}\n{traceback.format_exc()}")
                    empty_fig, ax = plt.subplots(figsize=(10, 5))
                    ax.text(0.5, 0.5, '❌ 切换失败', ha='center', va='center', fontsize=14)
                    ax.axis('off')
                    plt.close(empty_fig)
                    # 错误时也更新按钮变体（基于最新文件列表）
                    current_available_logs = get_available_log_files()
                    button_updates = []
                    for j in range(50):
                        if j < len(current_available_logs):
                            f = current_available_logs[j]
                            variant = "primary" if f == target_file else "secondary"
                            button_updates.append(gr.update(variant=variant))
                        else:
                            button_updates.append(gr.update())

                    return (
                        gr.update(value=target_file),
                        gr.update(),
                        gr.update(),
                        0,
                        0,
                        [],
                        empty_fig,
                        f"❌ 文件切换失败: {str(e)[:80]}",
                        refresh_error_types(),  # ✅ Always use this helper
                        *button_updates
                    )
            return handler

        # 绑定到对应索引的按钮
        all_buttons[i].click(
            fn=create_handler(),
            # inputs=[current_log_file],
            outputs=[
                current_log_file,
                dashboard_components["start_date"],
                dashboard_components["end_date"],
                dashboard_components["total_count"],
                dashboard_components["error_type_count"],
                dashboard_components["top5_table"],
                dashboard_components["trend_plot"],
                dashboard_components["error_detail"],
                dashboard_components["error_type_dropdown"],
                *all_buttons
            ]
        )

    # === Bind dashboard events (same as before, but using current_log_file) ===
    # Example for reload button:
    dashboard_components["reload_data_btn"].click(
        fn=lambda sd, ed, ets, tn, lf: do_refresh(
            sd, ed, ets, source="manual", top_n=tn, log_file=lf
        ),
        inputs=[
            dashboard_components["start_date"],
            dashboard_components["end_date"],
            dashboard_components["error_type_dropdown"],
            dashboard_components["top_n_input"],
            current_log_file,
        ],
        outputs=[
            dashboard_components["total_count"],
            dashboard_components["error_type_count"],
            dashboard_components["top5_table"],
            dashboard_components["trend_plot"],
            dashboard_components["error_detail"],
            dashboard_components["error_type_dropdown"],
            dashboard_components["start_date"],
            dashboard_components["end_date"],
        ]
    )

    # === Initial load ===
    if available_logs:
        # Initialize analytics ONCE for the default file BEFORE UI loads
        # initialize_analytics(available_logs[0], clear_on_start=True)

        demo.load(
            fn=on_initial_load,
            inputs=[],
            outputs=[
                current_log_file,
                *all_buttons,
                dashboard_components["start_date"],
                dashboard_components["end_date"],
                dashboard_components["total_count"],
                dashboard_components["error_type_count"],
                dashboard_components["top5_table"],
                dashboard_components["trend_plot"],
                dashboard_components["error_detail"],
                dashboard_components["error_type_dropdown"],
            ]
        )

# ============= MAIN ENTRY POINT =============
if __name__ == '__main__':
    import argparse
    parser = argparse.ArgumentParser(description='PHP-FPM Slow Log 分析网页版')
    parser.add_argument('--host', default='0.0.0.0', help='Host to bind to')
    parser.add_argument('--port', type=int, default=7860, help='Port to bind to')
    parser.add_argument('--share', action='store_true', help='Create public share link')

    args = parser.parse_args()

    print("=" * 80)
    print("PHP-FPM SLOW LOG 分析网页版")
    print("=" * 80)
    print(f"点击访问: http://127.0.0.1:8086/php-error-analytics/")
    print("=" * 80)

    demo.launch(
        server_name=args.host,
        server_port=args.port,
        share=args.share,
        prevent_thread_lock=False,
        inbrowser=False,
        favicon_path=None,
        css="""
    .file-selector-container {
        margin-top: 0rem;
        margin-bottom: 1rem;
    }
    .file-selector-container .file-button-row {
        display: flex;
        flex-wrap: wrap;
        gap: 8px;
        justify-content: flex-start;
        margin-bottom: 6px;
    }
    .file-selector-container .file-button {
        min-width:220px !important;
        max-width:230px !important;
        height: 40px;
        padding: 2px 4px;
        text-align: center;
        flex: 1 1 calc(25% - 10px);
        box-sizing: border-box;
        white-space: pre-line; /* respects \n */
        line-height: 1.3;
        font-size: 12px;
    }
    .file-selector-container .refresh-row {
        margin-top: 0px;  /* Closer to file buttons */
        margin-bottom: 1rem;
        justify-content: flex-start;
    }
    .file-selector-container .refresh-btn {
        width: 90px !important;
        margin-left: 0;
        margin-right: auto;
        flex: none !important;
        background-color: #3498db !important; 
        color: white !important; 
    }
    .file-selector-container .refresh-btn:hover {
        background-color: #2980b9 !important;  /* Darker blue on hover */
    }
    @media (max-width: 768px) {
        .file-selector-container .file-button {
            flex: 1 1 calc(50% - 10px);
        }
        .file-selector-container .refresh-btn {
            width: 60% !important;
            max-width: 100% !important;
            min-width: 100% !important;
        }
    }
    #current-file-display {
        margin-top: 10px;
        margin-bottom: 20px;
        font-size: 14px;
        color: #2c3e50;
        font-weight: 500;
    }
    """
    )
