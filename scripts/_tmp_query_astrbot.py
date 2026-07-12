import sqlite3
conn=sqlite3.connect('/app/data/luomocore.db')
print('astrbot_snapshots', conn.execute('SELECT COUNT(*) FROM astrbot_snapshots').fetchone()[0])
print('monitored_services', conn.execute('SELECT COUNT(*) FROM monitored_services').fetchone()[0])
row=conn.execute('SELECT instance_name, server_name, webui_reachable, api_reachable, bot_count, plugin_count, provider_count, mcp_count, skill_count, recent_error_count, recent_warning_count, summary FROM astrbot_snapshots ORDER BY id DESC LIMIT 1').fetchone()
print('latest', row)
