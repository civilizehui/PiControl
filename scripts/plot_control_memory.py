"""Export measured memory curves using Matplotlib, after runs finish."""
import json
from pathlib import Path
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
root=Path(__file__).resolve().parents[1]/'docs/control-0.7.0'
normal=json.loads((root/'soak-20min-normal.json').read_text())['resources']
profile=json.loads((root/'soak-30min.memory.json').read_text())
fig,axes=plt.subplots(3,1,figsize=(10,8),layout='constrained')
t=[(r['at']-normal[0]['at'])/60 for r in normal]
axes[0].plot(t,[r['rss_mb'] for r in normal],color='#087f8c',linewidth=1.3)
axes[0].set_title('Normal run: panel process RSS (no allocation tracing)',loc='left');axes[0].set_ylabel('RSS / MiB')
axes[1].plot([r['seconds']/60 for r in profile],[r['rss_mb'] for r in profile],color='#7764bf',marker='o',markersize=3)
axes[1].set_title('Diagnostic run: RSS including tracing overhead',loc='left');axes[1].set_ylabel('RSS / MiB')
axes[2].plot([r['seconds']/60 for r in profile],[r['live_python_mb'] for r in profile],color='#258b5d',marker='o',markersize=3)
axes[2].set_title('Diagnostic run: live allocations traced after base imports',loc='left');axes[2].set_ylabel('Allocated / MiB')
for ax in axes:
 ax.grid(alpha=.2);ax.set_xlabel('Minutes since this run started');ax.spines[['top','right']].set_visible(False);ax.set_ylim(bottom=0)
fig.suptitle('Pi Control 0.7.0 | Isolated simulated load | No robot motion',fontsize=13)
fig.savefig(root/'memory-curves.png',dpi=160)
