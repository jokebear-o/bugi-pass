"""외부 경로 API가 반환한 실제 노선 좌표만 지도에 표시한다.
실제 노선 좌표가 없으면 마커만 표시하고 직선으로 가짜 경로를 그리지 않는다.
"""
from __future__ import annotations
import folium
from services.transit import Itinerary


def make_route_map(itinerary:Itinerary)->folium.Map:
    locations=[(p.lat,p.lon) for p in itinerary.stops]
    m=folium.Map(location=locations[0],zoom_start=12,tiles='OpenStreetMap',control_scale=True)
    for i,p in enumerate(itinerary.stops):
        folium.Marker(location=(p.lat,p.lon),popup=folium.Popup(f'<b>{"출발지" if i==0 else str(i)+"번째 방문지"}</b>: {p.name}',max_width=220),
                      tooltip=(f'출발지: {p.name}' if i==0 else f'{i}번째 방문지: {p.name}'),
                      icon=folium.Icon(color='green' if i==0 else 'blue',icon='info-sign')).add_to(m)
    for leg in itinerary.legs:
        for line in leg.polylines:
            folium.PolyLine(line,weight=5,opacity=0.8,tooltip=f'{leg.start.name} → {leg.end.name} ({leg.provider} 노선)').add_to(m)
    if len(locations)>1:
        m.fit_bounds(locations,padding=(25,25))
    return m
