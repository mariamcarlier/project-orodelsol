'use strict';

(function () {
    const canvas = document.getElementById('ventasChart');
    const dataElement = document.getElementById('ventas-chart-data');

    if (!canvas || !dataElement || typeof Chart === 'undefined') return;

    const ventas = JSON.parse(dataElement.textContent);
    const hayVentas = ventas.values.some((valor) => valor > 0);

    new Chart(canvas, {
        type: 'line',
        data: {
            labels: ventas.labels,
            datasets: [{
                data: ventas.values,
                borderColor: '#C9A84C',
                backgroundColor: 'rgba(201, 168, 76, 0.16)',
                fill: true,
                tension: 0.35,
                pointRadius: 3.5,
                pointBackgroundColor: '#C9A84C',
                pointBorderColor: '#FAF8F4',
                pointHoverBackgroundColor: '#785041',
                pointHoverBorderColor: '#C9A84C',
                pointHoverRadius: 5.5,
            }],
        },
        options: {
            maintainAspectRatio: false,
            plugins: {
                legend: { display: false },
                tooltip: { enabled: hayVentas },
            },
            scales: {
                x: {
                    grid: { color: 'rgba(120, 80, 65, 0.12)' },
                    ticks: { color: '#785041' },
                },
                y: {
                    beginAtZero: true,
                    grid: { color: 'rgba(120, 80, 65, 0.12)' },
                    ticks: {
                        color: '#785041',
                        callback(valor) {
                            return new Intl.NumberFormat('es-CO', {
                                style: 'currency',
                                currency: 'COP',
                                maximumFractionDigits: 0,
                            }).format(valor);
                        },
                    },
                },
            },
        },
        plugins: [{
            id: 'sinVentas',
            afterDraw(chart) {
                if (hayVentas) return;
                const { ctx, chartArea } = chart;
                if (!chartArea) return;
                ctx.save();
                ctx.fillStyle = '#785041';
                ctx.font = '14px Questrial, Arial, sans-serif';
                ctx.textAlign = 'center';
                ctx.textBaseline = 'middle';
                ctx.fillText(
                    'Sin datos de ventas todavía',
                    (chartArea.left + chartArea.right) / 2,
                    (chartArea.top + chartArea.bottom) / 2
                );
                ctx.restore();
            },
        }],
    });
})();
