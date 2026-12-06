import cv2
import zxingcpp
from parsers import parse_barcode
from services.route_finder import RouteFinder

# Load route finder with KML file name (or file path)
route_finder = RouteFinder("Route Boundary Map.kml")

image = cv2.imread("ShippingLabelExample.jpeg")
results = zxingcpp.read_barcodes(image)

for barcode in results:
    if barcode.format == zxingcpp.BarcodeFormat.PDF417:
        parsed_data = parse_barcode(barcode.text)
        recipient = parsed_data.get("recipient", {})

        # Get route code automatically
        route_code = route_finder.get_route_code(recipient)

        print("=== SHIPPING LABEL DATA ===")
        print(f"Recipient:  {recipient.get('name')}")
        print(f"Address:    {recipient.get('street')}, {
        recipient.get('city')}")
        print(f"Route Code: {route_code}")

        print("\n=== PACKAGE INFO ===")
        pkg = parsed_data.get('package', {})
        print(f"Tracking #: {pkg.get('tracking_number')}")
        print(f"Weight:     {pkg.get('weight')}")
        print(f"Contents:   {pkg.get('description')}")