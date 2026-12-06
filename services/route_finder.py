import xml.etree.ElementTree as ET
from geopy.geocoders import Nominatim
from shapely.geometry import Point, Polygon, LineString


class RouteFinder:
    def __init__(self, kml_file_path: str):
        self.geolocator = Nominatim(user_agent="fedex_shipping_app")
        self.polygons = []  # Stores tuples of (route_name, shapely_geometry)

        self._load_kml_polygons(kml_file_path)

    def _strip_tag(self, tag: str) -> str:
        """Helper to ignore XML namespace prefixes."""
        return tag.split('}')[-1] if '}' in tag else tag

    def _load_kml_polygons(self, kml_path: str):
        """Reads standalone .kml file and extracts all boundary shapes and route names."""
        tree = ET.parse(kml_path)
        root = tree.getroot()

        # Traverse every element in the KML XML tree
        for elem in root.iter():
            if self._strip_tag(elem.tag) == 'Placemark':
                name = "Unnamed Route"
                coord_tuples = []

                # Look inside the Placemark for the route name and coordinate set
                for child in elem.iter():
                    tag_name = self._strip_tag(child.tag)

                    if tag_name == 'name' and child.text:
                        name = child.text.strip()

                    elif tag_name == 'coordinates' and child.text:
                        # Parse KML 'lon,lat,alt' coordinate pairs
                        raw_coords = child.text.strip().split()
                        for c in raw_coords:
                            parts = c.split(',')
                            if len(parts) >= 2:
                                try:
                                    lon, lat = float(
                                        parts[0]), float(parts[1])
                                    coord_tuples.append((lon, lat))
                                except ValueError:
                                    continue

                # Build Shapely geometry from coordinates
                if len(coord_tuples) >= 3:
                    poly = Polygon(coord_tuples)
                    self.polygons.append((name, poly))
                elif len(coord_tuples) == 2:
                    line = LineString(coord_tuples)
                    self.polygons.append((name, line))

    def get_route_code(self, recipient: dict) -> str:
        # Build address string from scanned label data
        address_str = f"{recipient.get('street')}, {recipient.get('city')}, {
            recipient.get('province_state')}, {recipient.get('postal_code')}"

        location = self.geolocator.geocode(address_str)
        if not location:
            # Fallback 1: Try street + postal code
            location = self.geolocator.geocode(f"{recipient.get('street')}, {
                                               recipient.get('postal_code')}")

        if not location:
            return "Address Geocoding Failed"

        pin = Point(location.longitude, location.latitude)

        # Check which route polygon encompasses the coordinate pin
        for route_name, geom in self.polygons:
            if isinstance(geom, Polygon):
                if geom.contains(pin) or geom.intersects(pin):
                    return route_name
            elif isinstance(geom, LineString):
                if geom.buffer(0.0005).contains(pin):
                    return route_name

        return "No Route Found"
