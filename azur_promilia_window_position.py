"""Keep a restored overlay wholly inside one connected monitor's work area."""


def visible_position(x, y, width, height, work_areas):
    x,y=int(x),int(y)
    if not work_areas:
        return x,y
    candidates=[]
    for left,top,right,bottom in work_areas:
        cx=min(max(x,left),max(left,right-width))
        cy=min(max(y,top),max(top,bottom-height))
        candidates.append(((cx-x)**2+(cy-y)**2,cx,cy))
    _,x,y=min(candidates)
    return x,y
