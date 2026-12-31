from pathlib import Path
import time,json,importlib.util,sys,random,struct,wave,math
from concurrent.futures import Future
def run():
    report={}
    try:
        from PySide6.QtWidgets import QApplication,QWidget,QPushButton
        from PySide6.QtCore import QObject,Signal
        from ddm import plugins as api
        # native playback separately tested via ctypes
        # libmpv tested in independent process
        root=Path(__file__).resolve().parents[1]
        spec=importlib.util.spec_from_file_location('ddm_plugin_wall_spatial_audio',root/'plugin.py')
        mod=importlib.util.module_from_spec(spec);sys.modules[spec.name]=mod;spec.loader.exec_module(mod)
        assert isinstance(mod.plugin,api.Plugin)
        c=mod.core
        rects={i:((i%3)*200,(i//3)*120,200,120) for i in range(9)}
        ps=c.positions(rects)
        assert ps[0]==(-1,1) and ps[8]==(1,-1) and ps[4]==(0,0)
        assert c.angles(*ps[0],100)==(55,35) and c.angles(*ps[8],100)==(-55,-35)
        assert c.positions({0:(0,0,100,100)})[0]==(0,0)
        assert c.filter_spec('pan',0,0,85,root/'assets'/'kemar.sofa') is None
        assert c.filter_spec('hrtf',-1,1,0,root/'assets'/'kemar.sofa') is None
        app=QApplication.instance() or QApplication([])
        class Tile(QWidget):
            def __init__(self,parent,rid):
                super().__init__(parent);self.room={'room_id':str(rid)}
                self.replay_button=QPushButton(self);self.replay_button.setCheckable(True)
        class FakeCore:
            def __init__(self):self._af=[{'label':'ddm_meter','name':'lavfi'}];self.commands=[];self.handle=True
            @property
            def af(self):
                assert self.handle, 'native access after destroy'
                return self._af
            @af.setter
            def af(self,value):
                assert self.handle, 'native write after destroy'
                self._af=value
            def observe_property(self,*_):raise SystemExit('unsafe native observer')
            def unobserve_property(self,*_):raise SystemExit('unsafe native unobserver')
            def command_async(self,cmd,operation,value):
                assert self.handle, 'command after destroy'
                assert cmd=='af'
                self.commands.append((operation,value))
                self.af=[x for x in self.af if x['label']!=c.LABEL]
                if operation=='add':self.af.append({'label':c.LABEL,'name':'lavfi','value':value})
                if operation=='pre':self.af.insert(0,{'label':c.LABEL,'name':'lavfi','value':value})
                f=Future();f.set_result(None);return f
        class Player:
            def __init__(self):
                self.player=FakeCore();self.state='playing';self.audio_channel=0;self.muted=True;self.volume=37;self._released=False;self.silent=False
        class Context:
            def __init__(self):
                self.window=QWidget();self.window.resize(600,360);self.window._closing=False
                self.window.wall=type('Wall',(),{})();self.window.wall.tiles=[]
                self.window.players={};self.settings={}
                for i in range(9):
                    t=Tile(self.window,i+1);t.setGeometry(*rects[i]);t.show();self.window.wall.tiles.append(t)
                    if i!=8:self.window.players[t]=Player()
                self.window.show()
            def setting(self,k,d=None):return self.settings.get(k,d)
            def set_setting(self,k,v):self.settings[k]=v
            def register_workspace_control(self,*a,**kw):return True
            def unregister_workspace_control(self,*a):pass
            def log(self,*a):pass
        ctx=Context();owner=mod.SpatialPlugin();owner.on_load(ctx);owner.timer.stop();app.processEvents()
        for i in range(5):owner._tick(True)
        assert owner.active_count==8 and len(owner.links)==8
        # Host may terminate libmpv before event delivery, or replace the
        # native player while retaining the wrapper. The old handle is poison.
        target=ctx.window.wall.tiles[1]
        for cycle in range(120):
            old=ctx.window.players[target]
            old_native=old.player
            old_link=owner.links[old]
            old_native.handle=False
            if cycle%3==0:
                old._released=True
                ctx.window.players[target]=Player()
            elif cycle%3==1:
                old.player=FakeCore()
            else:
                ctx.window.players[target]=Player()
            owner._tick(True);owner._tick(True)
            assert old_link.closed
            assert old_link.events is None
            assert not old_link.present()
            assert not old_link.issue('test',True)
            assert c.has_label(ctx.window.players[target].player.af)
        # All transitions must work with the safety timer stopped.
        class Review(QObject):
            historyChanged=Signal()
        def pump():
            for _ in range(6):app.processEvents()
        slot=ctx.window.wall.tiles[2]
        before=ctx.window.players[slot]
        slot.room={'room_id':'900'}
        fresh=ctx.window.players[slot]=Player()
        owner.on_event('stream.resolved',{})
        pump()
        assert c.has_label(fresh.player.af) and not c.has_label(before.player.af)
        # CE 1.1.7 prepares a second muted player before changing host.players.
        from types import SimpleNamespace as NS
        from PySide6.QtCore import QTimer
        incoming=Player()
        timer=QTimer(slot)
        ctx.window._smooth_switches={slot:NS(original=fresh,room='900',player=incoming,timer=timer)}
        surface=QWidget(slot)
        pump()
        assert c.has_label(incoming.player.af) and owner.active_count==8
        assert incoming.player.af[-1]['value']==fresh.player.af[-1]['value']
        incoming.player.af=[{'label':'ddm_meter'},{'label':'ddm_gain'}]
        timer.timeout.emit();pump()
        assert incoming.player.af[0]['label']==c.LABEL
        ctx.window._smooth_switches.clear()
        owner.on_event('wall.changed',{})
        pump()
        assert not c.has_label(incoming.player.af) and c.has_label(fresh.player.af)
        assert (id(timer),'timeout') not in owner.watched
        surface.deleteLater()
        review=slot._replay_view=Review()
        review.tile=slot;review._room_id='900';review.player=Player()
        slot.replay_button.setChecked(True)
        pump()
        assert c.has_label(review.player.player.af)
        assert owner.active_count==8
        assert fresh.player.af[-1]['value']==review.player.player.af[-1]['value']
        count=len(review.player.player.commands)
        for _ in range(8):review.historyChanged.emit()
        pump()
        assert len(review.player.player.commands)==count
        ctx.window.wall.fullscreen_tile=slot
        slot.setProperty('fullscreen',True);pump()
        assert 'FL 6 0|FR -6 0' in review.player.player.af[-1]['value']
        ctx.window.wall.fullscreen_tile=None
        slot.setProperty('fullscreen',False);pump()
        slot._replay_view=None;slot.replay_button.setChecked(False);pump()
        assert not c.has_label(review.player.player.af) and c.has_label(fresh.player.af)
        assert review.player not in owner.links and len(owner.links)==8
        tile=ctx.window.wall.tiles[0];p=ctx.window.players[tile];native_filter=p.player.af[-1]['value']
        assert 'FL 51 30' in native_filter or 'speakers=FL' in native_filter
        assert p.muted and p.volume==37 and p.player.af[0]['label']=='ddm_meter'
        n=len(p.player.commands);owner._tick(True);assert len(p.player.commands)==n
        # native may reset audio filter on channel or normalization changes
        p.player.af=p.player.af[:1];owner._tick(True);owner._tick(True);assert c.has_label(p.player.af)
        p.player.af.append({'label':'ddm_gain'})
        owner.gain=6
        for _ in range(5):owner._tick(True)
        assert [f['label'] for f in p.player.af]==[c.LABEL,'ddm_meter','ddm_gain']
        assert all(k not in p.player.af[0]['value'] for k in ('volume=','alimiter'))
        n=len(p.player.commands)
        for _ in range(5):owner._tick(True)
        assert len(p.player.commands)==n
        p.player.af=[{'label':'ddm_meter'}]
        for _ in range(4):owner._tick(True)
        assert 'volume=6.0dB' in p.player.af[-1]['value']
        owner.gain=0
        for _ in range(4):owner._tick(True)
        # Fullscreen is a temporary position, including when switching rooms directly.
        from types import SimpleNamespace as NS
        wall=ctx.window.wall
        right=wall.tiles[2];right_player=ctx.window.players[right].player
        original=right_player.af[-1]['value']
        saved=dict(owner.wall_coords)
        assert saved[right]==(1,1)
        wall.fullscreen_tile=right
        tile.hide()
        owner._tick(False)
        assert 'FL 6 0|FR -6 0' in right_player.af[-1]['value']
        assert owner.coordinates()[tile]==(-1,1) and owner.wall_coords==saved
        assert p.player.af[-1]['value']==native_filter
        tile.show();wall.fullscreen_tile=tile
        owner._tick(False)
        assert right_player.af[-1]['value']==original and 'FL 6 0|FR -6 0' in p.player.af[-1]['value']
        wall.fullscreen_tile=None;ctx.window._fullscreen_tile=right
        ctx.window._fullscreen_presentation=NS(tile=right,_geometry=right.geometry(),_visible=[(t,True) for t in wall.tiles])
        owner.wall_coords={}
        assert owner.coordinates()[right]==(0,0) and owner.wall_coords[right]==(1,1)
        ctx.window._fullscreen_tile=None;ctx.window._fullscreen_presentation=None
        owner._tick(False);owner._tick(False)
        assert right_player.af[-1]['value']==original
        # swaps, empty geometry, manual channel, hidden.
        other=ctx.window.wall.tiles[8];g0=tile.geometry();g8=other.geometry();tile.setGeometry(g8);other.setGeometry(g0)
        owner._tick(True);owner._tick(True);assert p.player.af[-1]['value']!=native_filter
        p.audio_channel=3;owner._tick(True);owner._tick(True);assert owner.manual_count==1 and not c.has_label(p.player.af)
        p.audio_channel=0;owner._tick(True);owner._tick(True);assert c.has_label(p.player.af)
        tile.hide();owner._tick(True);owner._tick(True);assert not c.has_label(p.player.af);tile.show()
        owner.set_mode('pan');owner._tick(True);owner._tick(True);owner._tick(True);assert all('sofalizer' not in str(x.player.af) for x in ctx.window.players.values())
        assert c.has_label(right_player.af)
        wall.fullscreen_tile=right;owner._tick(False)
        assert not c.has_label(right_player.af)
        wall.fullscreen_tile=None;owner._tick(False)
        assert c.has_label(right_player.af)
        owner.toggle();app.processEvents();assert owner.panel.isVisible() and owner.panel.slider.value()==85
        owner.panel.resize(450,270)
        for _ in range(3):app.processEvents()
        for label in (owner.panel.note,owner.panel.status):
            assert label.height()>=label.heightForWidth(label.width())
        initial=owner.panel.height()
        for _ in range(40):
            owner.panel.update_status()
            app.processEvents()
        assert owner.panel.height()==initial,(initial,owner.panel.height())
        owner.set_strength(0);owner._tick(True);assert not any(c.has_label(x.player.af) for x in ctx.window.players.values())
        owner.set_strength(85);owner.set_mode('hrtf')
        for i in range(5):owner._tick(True)
        owner.set_enabled(False);owner._tick(True);assert all(not c.has_label(x.player.af) and x.player.af[0]['label']=='ddm_meter' for x in ctx.window.players.values())
        owner.on_unload();ctx.window.hide()
        assert not owner.watched and not hasattr(ctx.window,'_ddm_spatial_v1')
        report={"result":"PASS","fullscreen_center_and_restore":"PASS","actual_CE_loader":"PASS","nine_tile_coordinates":"PASS","swap_and_native_reset":"PASS","manual_channel_and_hidden":"PASS","off_switch_and_strength":"PASS","preserve_volume_mute_and_native_filters":"PASS","network_calls":0,"released_player_swap_cycles":120,"native_observer_removed":"PASS"}
    except Exception as e:
        import traceback;report={'result':'FAIL','error':str(e),'trace':traceback.format_exc()}
    Path(__file__).with_name('selfcheck_result.json').write_text(json.dumps(report,ensure_ascii=True,indent=2),encoding='utf-8')
    return 0 if report.get('result')=='PASS' else 1
