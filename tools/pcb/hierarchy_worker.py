"""Placement worker in KiCad's own Python (host.PYTHON), with no copper routing."""
import json,sys
from pathlib import Path
import pcbnew as p
from worker import create,bbox,vector,stable_id,require_native


def main():
    input_path,board_path,plan_path,result_path=map(Path,sys.argv[1:])
    require_native(p)
    plan=json.loads(input_path.read_text());groups={}
    for c in plan['components']:groups.setdefault(c['sheetname'],[]).append(c)
    # Fixed functional tiles are intentionally spacious for first package review.
    placements={};bounds={}
    for index,(name,parts) in enumerate(groups.items()):
        left=20+(index%4)*65;top=20+(index//4)*39
        x,y=left,top;row_height=0
        for c in sorted(parts,key=lambda c:c['reference']):
            family,name_fp=c['footprint'].split(':')
            fp=p.FootprintLoad(str(Path(plan['footprint_root'])/(family+'.pretty')),name_fp)
            if fp is None:raise ValueError('Missing footprint')
            fp.SetReference(c['reference']);fp.SetValue(c['value']);fp.SetPosition(vector(0,0))
            a,b,r,d=bbox(fp);width=r-a;height=d-b
            if x+width>left+60:x=left;y+=row_height+3;row_height=0
            if y+height>top+34:raise ValueError('Functional tile overflow: '+name)
            c['placement']=[round(x-a,6),round(y-b,6),0]
            placements[c['reference']]=c['placement'];bounds[c['reference']]=[x,y,x+width,y+height]
            x+=width+3;row_height=max(row_height,height)
    plan_path.write_text(json.dumps(plan,indent=2),encoding='utf-8')
    result=create(plan,board_path)
    # Non-copper notes identify the deliberately unqualified trial.
    board=p.LoadBoard(str(board_path))
    for i,text in enumerate(['PLACEMENT TRIAL ONLY - NOT FOR FABRICATION',
        'NO ROUTING - EXTERNAL ISOLATED SUPPLIES - INSULATION NOT QUALIFIED']):
        item=p.PCB_TEXT(board);item.SetText(text);item.SetLayer(p.Dwgs_User)
        item.SetPosition(vector(150,218+i*3));item.SetTextSize(vector(1,1));stable_id(item,'trial-note/'+str(i));board.Add(item)
    p.SaveBoard(str(board_path),board)
    from worker import inspect
    result=inspect(p.LoadBoard(str(board_path)),plan)
    result.update(functional_groups=list(groups),placement_method='deterministic functional tiles and native footprint bounding boxes')
    result_path.write_text(json.dumps(result,indent=2),encoding='utf-8')
    print('Saved and reloaded',len(placements),'footprints; no copper routing.')


if __name__=='__main__':main()
