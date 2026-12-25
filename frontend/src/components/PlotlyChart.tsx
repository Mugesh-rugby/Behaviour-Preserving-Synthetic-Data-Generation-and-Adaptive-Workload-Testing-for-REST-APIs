import { useEffect, useRef } from 'react';
import Plotly from 'plotly.js-dist-min';

interface PlotlyChartProps {
  data: any[];
  layout?: Record<string, any>;
  height?: number;
}

const CHART_COLORWAY = ['#38bdf8', '#14b8a6', '#22c55e', '#a1a1aa', '#f59e0b'];

export function PlotlyChart({ data, layout = {}, height = 280 }: PlotlyChartProps) {
  const ref = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    const mergedLayout = {
      autosize: true,
      height,
      colorway: CHART_COLORWAY,
      margin: { l: 48, r: 20, t: 36, b: 42 },
      paper_bgcolor: 'rgba(0,0,0,0)',
      plot_bgcolor: '#111113',
      font: { color: '#d4d4d8', size: 11, family: 'Inter, system-ui, sans-serif' },
      hoverlabel: {
        bgcolor: '#18181b',
        bordercolor: '#3f3f46',
        font: { color: '#f4f4f5', size: 11 },
      },
      ...layout,
      xaxis: {
        gridcolor: '#222226',
        zerolinecolor: '#34343b',
        linecolor: '#26262b',
        tickfont: { color: '#a1a1aa' },
        ...(layout.xaxis || {}),
      },
      yaxis: {
        gridcolor: '#222226',
        zerolinecolor: '#34343b',
        linecolor: '#26262b',
        tickfont: { color: '#a1a1aa' },
        ...(layout.yaxis || {}),
      },
      legend: {
        orientation: 'h',
        y: -0.22,
        font: { color: '#a1a1aa', size: 11 },
        ...(layout.legend || {}),
      },
    };
    Plotly.react(el, data, mergedLayout, { responsive: true, displayModeBar: false });
    return () => {
      Plotly.purge(el);
    };
  }, [data, layout, height]);

  return <div ref={ref} className="w-full" />;
}
