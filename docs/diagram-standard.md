# MAGI AWS diagram standard · magi-aws.drawio.v2

AWS takes precedence over video guidance. Existing v1 files remain immutable.

1. [MAGI] Show only accepted Terraform facts. Omit missing features.
2. [MAGI] Ground every arrow in a route, rule or reference.
3. [AWS] Use current official stencils only for their intended service or resource.
4. [AWS] Build frames, then icons, then connectors.
5. [Video] AWS Cloud → Region → VPC → Subnet → resource. Equal symmetric subnets belong to VPC. Availability Zone is a sibling extending above and below VPC. [MAGI] Label Region and Availability Zone. Use “chosen by AWS” for unspecified placement. Merge redundant singletons.
6. [MAGI] Keep regional services and IAM outside VPC, Internet and users outside AWS Cloud.
7. [MAGI] Internet gateway straddles VPC. Public load balancers and NAT gateways belong in public subnets, databases in private ones.
8. [AWS] Transparent 1.25 pt frames. Solid AWS Cloud ink, VPC #8C4FFF, Public subnet #7AA116, Private subnet #00A4A6, Security group #DD344C. Region dotted and Availability Zone dashed #00A4A6. Auto Scaling group dashed #ED7100. Other groups #7D8998.
9. [AWS] Nest with ≥5 px clearance. [MAGI] Target 12 px.
10. [AWS] Security group surrounds protected resources. [MAGI] Details only.
11. [AWS] Preserve icon shape, orientation and colors. [Video] Service icons 60 px, resources 36 px.
12. [AWS] Arial 12 pt, two lines maximum for service names. Keep words and Amazon/AWS prefixes together.
13. [AWS] Start with full names. [MAGI] Keep AWS names in English in every language.
14. [MAGI] One line below each icon. Display the user name in title case with spaces and uppercase abbreviations, preserving intentional capitals. Suggest ≤20 lowercase hyphenated characters. Middle-shorten long labels, retain original names for hover, accessibility, inspector and details. Otherwise use AWS names and number duplicates. Downward arrows run straight down behind the label, which floats on the line; no arrow ends at the bottom edge. Arrows from one icon share a trunk before they branch, sources with one target join a shared line, and every arrow takes the route with the fewest bends that stays clear of other icons. Upward arrows end just below the label.
15. [Video] Back labels with the canvas color and pad both ends.
16. [AWS] Solid 1.25 pt open arrows, straight or orthogonal.
17. [MAGI] Show request direction only.
18. [MAGI] Flow left to right. Avoid crossings and never cross icons or labels.
19. [MAGI] Protocol once. Ports and auxiliary relationships only in Details.
20. [AWS] If needed, use equal white numbered circles with bold black digits in reading order.
21. [MAGI] Aim for ≤12 icons per question. Split large systems by concern.
22. [MAGI] Use text or stroke patterns alongside color. Target 4.5:1 text contrast in either theme.
23. [MAGI] Accessible title only. No caption or legend. Preserve draw.io editability.
24. [MAGI] Frames hug their content and sit close together like layers. A free lane opens between subnet rows only when an arrow runs there. Readability wins over the 1.618 ratio suggested by [Video]. Subnets share one width; subnets in one row share one height, and an empty row only needs its title.
25. [Video] Larger frames sit behind smaller ones so inner elements stay clickable. [MAGI] Downward arrows are drawn first, then frames, other arrows and icons, so text is never struck through.
26. [MAGI] Default to names and protocol. Reserve space for accepted configuration, addresses, ports, steps and security rules. Show them on selection or via Details without moving geometry. Export the current state and retain the separate draw.io layer.

Reusable frames and icons are in [magi-aws.drawio-library.xml](magi-aws.drawio-library.xml) (draw.io, File > Open Library). `iac_agent/diagram_rules.py` proves the rules a machine can check. Tests apply it to generated diagrams.
