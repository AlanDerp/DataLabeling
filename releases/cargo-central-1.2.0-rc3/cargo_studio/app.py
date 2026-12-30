"""舱内点云标注工作台。"""
import argparse
import os
from pathlib import Path
import sys

import numpy as np
from PyQt6 import QtCore as C, QtGui as G, QtWidgets as W

from . import tasks, capture, session_state
from .snapshot_view import inspect as inspect_snapshot
from . import calibration_edit, reference_masks, box_edit
import tempfile
import json
from .backend import SamJob, default_backend
from .camera_view import polygon_mask
from .geometry import fuse_masks, load_calibration, project_points
from .upstream.model import Frame, AnnotationDocument
from .appearance import apply_style
from .workbench_ui import build_editor, swatch

TITLE = '舱内点云标注'
WORDS = ['', 'iron ore', 'steel cargo hold wall', 'bare steel floor', 'person', 'excavator arm', 'cargo grab']
VIEWS = {'forward':'普通前视', 'forward_hd':'高清前视'}


class Document(AnnotationDocument):
    def accept_candidates(self, ids, values):
        """各类别候选作为同一次可撤销编辑。"""
        return self._commit(self._indices(ids), values)


class Window(W.QMainWindow):
    def __init__(self, workspace, settings):
        super().__init__()
        self.store = tasks.TaskStore(workspace)
        self.settings = settings
        self.task = self.frame = self.doc = self.job = self.preview = None
        self.lasso_ids = np.empty(0,dtype=np.int64)
        self.candidate_dirty = False
        self.current_cam = ''
        self.projections = {}
        self.masks = {}
        self.prompts = {}
        self.points = np.empty((0, 4),np.float32)
        self.palette = np.zeros((7,3), np.uint8)
        self.setWindowTitle(TITLE)
        available = self.screen().availableGeometry()
        self.resize(min(1420,available.width()-24), min(850,available.height()-60))
        self.build()
        self.reload_tasks()
        remembered = self.settings.value('task','')
        if self.projects.findData(remembered) >= 0:
            self.choose_task(remembered)
        else:
            self.show_status('打开任务目录或 ZIP，开始标注。')

    def show_status(self, text):
        self.statusBar().showMessage(text)

    def notify_error(self, title, exc):
        W.QMessageBox.warning(self, title, str(exc))

    def action(self, menu, title, slot, shortcut=None):
        action = menu.addAction(title)
        action.triggered.connect(lambda checked=False: slot())
        if shortcut:
            action.setShortcut(shortcut)
            self.addAction(action)
        return action

    def button(self, layout, text, callback):
        button = W.QPushButton(text)
        button.clicked.connect(lambda checked=False: callback())
        layout.addWidget(button)
        return button

    def build(self):
        commands = W.QMenuBar()
        commands.setNativeMenuBar(False)
        commands.setObjectName('commands')
        file = commands.addMenu('任务')
        self.action(file,'打开任务目录…',self.open_directory,'Ctrl+O')
        self.action(file,'导入任务压缩包…',self.open_zip)
        self.action(file,'按帧拆分任务包…',self.split_task)
        self.action(file,'保存草稿',self.save,'Ctrl+S')
        self.action(file,'导出当前帧 PCD…',self.export)
        edit = commands.addMenu('编辑')
        self.action(edit,'撤销上一步',lambda:self.history(False),'Ctrl+Z')
        self.action(edit,'重做',lambda:self.history(True),'Ctrl+Shift+Z')
        self.action(edit,'手动套索',lambda:self.lasso_button.click(),'Ctrl+L')
        self.action(edit,'立方体框选与局部裁剪…',lambda:box_edit.open_box(self))
        self.action(edit,'退出局部模式',lambda:box_edit.exit_local(self))
        self.action(edit,'配置当前机位标定…',lambda:calibration_edit.edit(self))
        self.action(edit,'载入二维参考标注…',lambda:reference_masks.open_masks(self))
        self.action(edit,'模型设置…',self.configure)
        self.action(commands.addMenu('审核'),'团队审核…',self.review)
        self.action(commands.addMenu('帮助'),'工作台使用说明',self.help)

        build_editor(self,commands)

    def reload_tasks(self):
        self.projects.clear()
        for task in self.store.list_tasks():
            self.projects.addItem(task.name,task.id)
        self.projects.setCurrentIndex(-1)

    def open_directory(self):
        path=W.QFileDialog.getExistingDirectory(self,'选择任务目录')
        if path:
            self.import_path(path)

    def open_zip(self):
        path,_=W.QFileDialog.getOpenFileName(self,'选择任务压缩包','','任务压缩包 (*.zip)')
        if path:
            self.import_path(path)

    def import_path(self,path):
        if not self.can_leave():
            return
        try:
            path=Path(path)
            manifests=capture.sessions(path) if path.is_file() and path.suffix.lower()=='.zip' else []
            if manifests:
                selected,ok=W.QInputDialog.getItem(self,'导入采集会话','选择一个会话',manifests,0,False)
                if not ok:
                    return
                with tempfile.TemporaryDirectory() as stage:
                    task=self.store.import_package(capture.prepare(path,selected,Path(stage)),required_ids=range(7))
            else:
                task=self.store.import_package(path,required_ids=range(7))
            self.reload_tasks()
            self.choose_task(task.id,checked=True)
        except Exception as exc:
            self.notify_error('导入任务失败',exc)

    def can_leave(self):
        if self.job:
            self.show_status('请先取消推理或等待结果。')
            return False
        return self.save() if self.doc and (self.doc.dirty or self.candidate_dirty) else True

    def choose_task(self,task_id,checked=False):
        if not checked and not self.can_leave():
            self.projects.setCurrentIndex(self.projects.findData(self.task.id) if self.task else -1)
            return
        try:
            task=self.store.get_task(task_id)
            index=max(0,next((i for i,f in enumerate(task.frames) if f.id==self.settings.value('frame/'+task_id)),0))
            self.activate(task,index)
        except Exception as exc:
            self.notify_error('打开任务失败',exc)

    def load_index(self,index):
        if not self.task:
            return
        if not self.can_leave():
            self.frames.setCurrentIndex(self.frames.findData(self.frame.id))
            return
        try:
            self.activate(self.task,index)
        except Exception as exc:
            self.frames.setCurrentIndex(self.frames.findData(self.frame.id))
            self.notify_error('读取帧失败',exc)

    def activate(self,task,index):
        if {c.id for c in task.classes} != set(range(7)):
            raise ValueError('此工作台要求 0（未标注）与六个正式类别（1 至 6）。')
        frame=task.frames[index]
        pts=tasks.read_xyzi(frame)
        draft=self.store.load_draft(task.id,frame.id)
        doc=Document(Frame(frame.pcd_path,pts,np.asarray(draft.labels,dtype=np.uint32)))
        projections={}
        for cam in frame.cameras:
            if cam.calibration_path:
                cal=load_calibration(cam.calibration_path)
                size=G.QImageReader(str(cam.image_path)).size()
                # Calibration is specific to one camera resolution.
                expected=cal.image_size
                if [size.width(),size.height()]!=list(expected):
                    raise ValueError('照片尺寸与标定不一致：'+cam.name)
                projections[cam.name]=project_points(pts[:,:3],cal)
        self.task,self.frame,self.doc,self.points,self.revision=task,frame,doc,pts,draft.revision
        self.projections,self.masks,self.preview=projections,{},None
        state=self.store.load_candidate_state(task.id,frame.id,expected_revision=draft.revision)
        self.masks,self.prompts=session_state.decode(state)
        self.candidate_dirty=False
        self.current_cam=None
        self.projects.setCurrentIndex(self.projects.findData(task.id))
        self.frames.clear()
        for f in task.frames:
            self.frames.addItem(f.id,f.id)
        self.frames.setCurrentIndex(index)
        self.lasso_ids = np.empty(0,dtype=np.int64)
        self.classes.clear()
        for cls in task.classes:
            color=G.QColor(cls.color)
            self.palette[cls.id]=[color.red(),color.green(),color.blue()]
            chip = swatch(cls.color)
            self.classes.addItem(chip,cls.name,cls.id)
            if cls.id:
                self.class_tiles[cls.id].setText(cls.name)
                self.class_tiles[cls.id].setIcon(chip)
        self.classes.setCurrentIndex(self.classes.findData(1))
        self.cameras.blockSignals(True)
        self.cameras.clear()
        for cam in frame.cameras:
            self.cameras.addItem(VIEWS.get(cam.name,cam.name),cam.name)
        self.cameras.setCurrentIndex(0 if frame.cameras else -1)
        self.cameras.blockSignals(False)
        self.workspace_stack.setCurrentIndex(1)
        for control in (self.tabs,self.rail,self.save_button,self.export_button):
            control.setEnabled(True)
        self.previous_frame.setEnabled(index > 0)
        self.next_frame.setEnabled(index + 1 < len(task.frames))
        self.frame_position.setText(f'{index+1} / {len(task.frames)}')
        self.cloud.set_cloud(pts)
        self.refresh_cloud()
        self.change_camera()
        if self.masks:
            self.project()
        self.settings.setValue('task',task.id)
        self.settings.setValue('frame/'+task.id,frame.id)
        self.setWindowTitle(f'{TITLE} · {task.name}')
        self.show_status(f'已载入 {len(pts):,} 个原始点，草稿版本 {self.revision}。')

    def change_class(self):
        code=self.classes.currentData()
        self.erase_button.setChecked(code == 0)
        for value, tile in self.class_tiles.items():
            tile.setChecked(value == code)
        self.prompt.setText(self.settings.value(f'prompt/{code}', WORDS[code]) if code is not None else '')
        if self.doc and self.current_cam:
            self.refresh_boxes()

    def change_camera(self):
        self.current_cam=self.cameras.currentData()
        self.photo.set_mode(self.image_tool.currentText())
        self.photo_stack.setCurrentIndex(int(bool(self.current_cam)))
        self.image_tool.setEnabled(bool(self.current_cam) and not self.job)
        self.show_points.setEnabled(bool(self.current_cam))
        self.run.setEnabled(bool(self.current_cam) and not self.job)
        if self.current_cam:
            self.photo.load(next(c.image_path for c in self.frame.cameras if c.name==self.current_cam))
            self.refresh_photo()

    def refresh_photo(self):
        if self.doc is None or not self.current_cam:
            return
        self.refresh_boxes()
        self.photo.render_masks(self.masks.get(self.current_cam,{}),self.palette)
        projection=self.projections.get(self.current_cam) if self.show_points.isChecked() else None
        self.photo.render_points(projection,self.doc.semantic_view,self.palette)

    def refresh_boxes(self):
        group=self.prompts.get(self.classes.currentData(),{}).get(self.current_cam,{})
        self.photo.render_boxes(group.get('boxes',[]),group.get('box_labels',[]))

    def add_box(self,coords,label):
        code=self.classes.currentData()
        if not code or not self.current_cam:
            return
        size=self.photo.base.pixmap().size()
        group=self.prompts.setdefault(code,{}).setdefault(self.current_cam,{'boxes':[],'box_labels':[]})
        group['boxes'].append([v/unit for v,unit in zip(coords,[size.width(),size.height()]*2)])
        group['box_labels'].append(label)
        self.candidate_dirty=True
        self.refresh_boxes()
        self.show_status('提示框已记录。点击“生成二维候选”应用到当前机位。')

    def clear_boxes(self):
        self.prompts.get(self.classes.currentData(),{}).pop(self.current_cam,None)
        self.candidate_dirty=True
        self.refresh_boxes()

    def draw_mask(self,vertices,add):
        code=self.classes.currentData()
        if not self.current_cam or not code:
            self.show_status('请先选择照片和一个目标类别。')
            return
        size=self.photo.base.pixmap().size()
        region=polygon_mask((size.width(),size.height()),vertices)
        masks=self.masks.setdefault(self.current_cam,{})
        if code not in masks:
            if not add:
                return
            masks[code]=region
        elif add:
            masks[code] |= region
        else:
            masks[code] &= ~region
        self.candidate_dirty=True
        self.project()

    def project(self):
        self.tabs.setCurrentIndex(1)
        available={k:v for k,v in self.masks.items() if k in self.projections and v}
        self.preview=fuse_masks(len(self.points),{k:self.projections[k] for k in available},available) if available else None
        self.refresh_photo()
        self.refresh_cloud()
        if self.current_cam and self.current_cam not in self.projections:
            self.show_status('该机位缺少标定，可圈选照片；三维投影需配置此机位标定。')

    def eligible(self):
        ids=box_edit.constrain_indices(self,self.preview.accepted_indices)
        return ids if self.overwrite.isChecked() else ids[self.doc.semantic_view[ids]==0]

    def refresh_cloud(self):
        if self.doc is None:
            return
        labels=self.doc.semantic_view
        colors=self.palette[labels].copy()
        if self.shade.currentIndex():
            data=self.points[:,2 if self.shade.currentIndex()==1 else 3]
            low,high=np.percentile(data,[2,98])
            g=np.clip((data-low)/max(high-low,1e-8),0,1)
            colors=np.column_stack((45+190*g,80+145*g,130+90*g)).astype(np.uint8)
        if self.preview is not None:
            ids=self.eligible()
            colors[ids]=[255,128,0]
            conflicts=box_edit.constrain_indices(self,self.preview.conflict_indices)
            colors[conflicts]=[255,63,142]
            self.summary.setText(f'橙色候选 {len(ids):,} 点　粉色冲突 {len(conflicts):,} 点（留待复核）')
        else:
            self.summary.setText('暂无可写入候选')
        self.lasso_ids = box_edit.constrain_indices(self,self.lasso_ids)
        colors[self.lasso_ids] = [255,255,255]
        self.lasso_count.setText(f'已选 {len(self.lasso_ids):,} 点')
        self.apply_lasso_button.setEnabled(bool(len(self.lasso_ids)))
        self.clear_lasso_button.setEnabled(bool(len(self.lasso_ids)))
        self.cloud.set_colors(colors)
        missing = int(np.count_nonzero(labels == 0))
        completed = len(labels)-missing
        self.progress.setValue(round(1000*completed/max(len(labels),1)))
        self.percentage.setText(f'{100*completed/max(len(labels),1):.1f}%')
        self.counts.setText(f'原始点 {len(labels):,}　 ·　 未标注 {missing:,}')
        self.undo_button.setEnabled(self.doc.can_undo)
        self.redo_button.setEnabled(self.doc.can_redo)
        self.accept_button.setEnabled(self.preview is not None and len(self.eligible()) > 0)
        self.clear_candidates.setEnabled(bool(self.masks))
        self.save_button.setText('保存修改' if self.doc.dirty or self.candidate_dirty else '保存草稿')

    def clear_masks(self):
        self.candidate_dirty=True
        self.masks={}
        self.preview=None
        self.refresh_cloud()
        self.refresh_photo()

    def accept(self):
        if self.preview is None:
            return
        ids=self.eligible()
        if len(ids)==0:
            self.show_status('当前没有可写入点。候选已保留，可修边、检查冲突或调整已标点保护。')
            return
        has_conflicts=bool(len(self.preview.conflict_indices))
        n=self.doc.accept_candidates(ids,self.preview.labels[ids])
        if box_edit.local_mask(self) is None and not has_conflicts:
            self.clear_masks()
        else:
            self.refresh_cloud()
            self.refresh_photo()
        message=f'已应用 {n:,} 个点的修改，可撤销。'
        self.show_status(message+('冲突点仍在预览中，供继续复核。' if has_conflicts else ''))

    def toggle_lasso(self,enabled):
        self.cloud.set_tool('lasso' if enabled else 'browse')
        self.lasso_escape.setEnabled(enabled)
        self.clear_lasso()
        self.show_manual_mode('lasso' if enabled else 'browse')

    def select_cloud_tool(self,key):
        self.lasso_button.setChecked(False)
        self.cloud.set_tool(key)
        self.show_manual_mode(key)

    def show_manual_mode(self,key):
        self.brush_controls.setVisible(key == 'brush')
        tips = {
            'browse':'左键旋转点云，右键平移，滚轮缩放。',
            'lasso':'按住左键拖出轮廓，核对白色选区后应用类别。',
            'brush':'拖动修改可见点。上方可输入画刷半径，Ctrl + 滚轮每格微调 1 像素。',
            'polygon':'单击添加顶点，双击或按回车完成赋类。'
        }
        for name, tool in self.mode_buttons.items():
            if name != 'lasso':
                tool.setChecked(name == key)
        self.manual_hint.setText(tips[key])
        self.tabs.setCurrentIndex(0)

    def clear_lasso(self):
        self.cloud.cancel_selection()
        self.lasso_ids = np.empty(0,dtype=np.int64)
        self.refresh_cloud()

    def apply_lasso(self):
        if self.doc is None or not len(self.lasso_ids):
            return
        ids = box_edit.constrain_indices(self,self.lasso_ids)
        changed = self.doc.assign_semantic(ids,self.lasso_class.currentData(),overwrite=True)
        self.clear_lasso()
        self.refresh_photo()
        self.show_status(f'已将 {changed:,} 个点改为“{self.lasso_class.currentText()}”，Ctrl+Z 可撤销。')

    def paint_cloud(self,ids):
        if self.lasso_button.isChecked():
            self.lasso_ids = np.asarray(ids, dtype=np.int64)
            self.refresh_cloud()
            self.show_status('白色选区可应用或取消。' if len(self.lasso_ids) else '未圈中可见点，请按住左键重新圈选。')
            return
        if self.doc is not None:
            self.doc.assign_semantic(box_edit.constrain_indices(self,ids),self.classes.currentData(),overwrite=True)
            self.refresh_cloud()
            self.refresh_photo()

    def history(self,redo):
        if self.doc and (self.doc.redo() if redo else self.doc.undo()):
            self.refresh_cloud()
            self.refresh_photo()

    def save(self):
        if not self.doc:
            return False
        if self.doc.dirty or self.candidate_dirty:
            try:
                draft=self.store.save_draft(self.task.id,self.frame.id,self.doc.semantic_view,
                                            expected_revision=self.revision,
                                            candidate_state=session_state.encode(self.masks,self.prompts))
            except Exception as exc:
                self.notify_error('草稿未保存',exc)
                return False
            self.revision=draft.revision
            self.doc.mark_saved()
            self.candidate_dirty=False
            self.refresh_cloud()
        self.show_status(f'草稿已保存，版本 {self.revision}。')
        return True

    def export(self):
        if not self.doc or not self.save():
            return
        missing=int((self.doc.semantic_view==0).sum())
        if missing:
            self.notify_error('尚未完成',f'本帧还有 {missing:,} 个未标点。草稿已保存，完成六类标注后可正式导出。')
            return
        path,_=W.QFileDialog.getSaveFileName(self,'导出逐点标注',self.frame.id+'_已标注.pcd','点云文件 (*.pcd)')
        if path:
            try:
                self.store.export_pcd(self.task.id,self.frame.id,Path(path),expected_revision=self.revision)
                self.show_status('已按原始点序导出：'+path)
            except Exception as exc:
                self.notify_error('导出失败',exc)

    def configure(self):
        dialog=W.QDialog(self)
        dialog.setWindowTitle('离线模型设置')
        form=W.QFormLayout(dialog)
        launcher=W.QLineEdit(self.settings.value('backend','') or default_backend())
        checkpoint=W.QLineEdit(self.settings.value('checkpoint',''))
        def browse(edit,folder):
            path=(W.QFileDialog.getExistingDirectory(dialog,'选择权重目录') if folder else
                  W.QFileDialog.getOpenFileName(dialog,'选择模型启动程序')[0])
            if path: edit.setText(path)
        for label,edit,folder in [('启动程序',launcher,False),('权重目录（可选）',checkpoint,True)]:
            row=W.QHBoxLayout()
            row.addWidget(edit)
            self.button(row,'浏览',lambda e=edit,f=folder:browse(e,f))
            form.addRow(label,row)
        t=W.QDoubleSpinBox()
        t.setRange(.01,.99)
        t.setSingleStep(.05)
        t.setValue(float(self.settings.value('threshold',.5)))
        form.addRow('掩膜阈值',t)
        row=W.QHBoxLayout()
        self.button(row,'保存',dialog.accept)
        self.button(row,'取消',dialog.reject)
        form.addRow(row)
        if dialog.exec():
            self.settings.setValue('backend',launcher.text().strip())
            self.settings.setValue('checkpoint',checkpoint.text().strip())
            self.settings.setValue('threshold',t.value())

    def predict(self):
        if not self.frame or self.job or not self.current_cam:
            return
        code=self.classes.currentData()
        prompt=self.prompt.text().strip()
        if not code or not prompt:
            self.show_status('请选择目标类别并填写提示词。')
            return
        launcher=self.settings.value('backend','') or default_backend()
        if not launcher or not os.access(launcher,os.X_OK):
            self.configure()
            launcher=self.settings.value('backend','') or default_backend()
            if not launcher or not os.access(launcher,os.X_OK):
                self.show_status('请配置本地模型启动程序。')
                return
        self.settings.setValue(f'prompt/{code}',prompt)
        images={cam.name:cam.image_path for cam in self.frame.cameras
                if self.both.isChecked() or cam.name==self.current_cam}
        self.tabs.setCurrentIndex(1)
        self.job=SamJob(launcher,images,code,prompt,float(self.settings.value('threshold',.5)),
                        self.settings.value('checkpoint',''),self,
                        view_boxes={c:v for c,v in self.prompts.get(code,{}).items() if c in images})
        self.job.complete.connect(lambda masks:self.inferred(code,masks))
        self.job.failed.connect(self.model_failed)
        self.run.setEnabled(False)
        self.cancel.setEnabled(True)
        self.image_tool.setEnabled(False)
        self.photo.set_mode('平移')
        self.job.proc.start()
        self.show_status('正在后台运行本地模型，可继续查看三维点云。')

    def finish_job(self):
        self.job.work.cleanup()
        self.job.deleteLater()
        self.job=None
        self.run.setEnabled(True)
        self.cancel.setEnabled(False)
        self.image_tool.setEnabled(True)
        self.photo.set_mode(self.image_tool.currentText())

    def inferred(self,code,masks):
        self.finish_job()
        self.tabs.setCurrentIndex(1)
        for camera,mask in masks.items():
            self.masks.setdefault(camera,{})[code]=mask
        self.candidate_dirty=True
        self.project()
        self.show_status('模型候选已就绪。可在照片上修边，核对三维高亮后接受。')

    def model_failed(self,message):
        self.finish_job()
        self.notify_error('模型任务',message)

    def open_review_snapshot(self,task,store):
        inspect_snapshot(self,task,store)

    def split_task(self):
        from .split_task import open_split
        open_split(self)

    def review(self):
        from .review import open_review
        open_review(self)

    def help(self):
        W.QMessageBox.information(self,'工作台使用说明',
            '打开任务目录或 ZIP（points、forward、forward_hd、classes.json 与各相机标定）。\n\n'
            '选择类别与机位。正负提示框点击两个对角，按机位独立保存至本次推理。也可在照片上直接圈选。双击、右键或回车完成轮廓，滚轮缩放。\n\n'
            '点击左侧“套索”并拖圈，在“手动标注”选择类别，再点“应用到选区”。Ctrl+Z 撤销，Ctrl+S 保存。\n\n'
            '橙色为可写入点，粉色为类别冲突。接受后可撤销。三维画刷和多边形可直接修订可见点。\n\n'
            '保存草稿后可退出续标。所有原点完成归类后导出 PCD。模型在“编辑 → 模型设置”配置。')

    def closeEvent(self,event):
        if self.can_leave():
            if self.task:
                self.settings.setValue('layout/views',self.split.saveState())
                self.settings.setValue('layout/camera',self.side_split.saveState())
            event.accept()
        else:
            event.ignore()


def main():
    parser=argparse.ArgumentParser(description=TITLE)
    parser.add_argument('package',nargs='?')
    parser.add_argument('--workspace',type=Path)
    parser.add_argument('--verify-workflow', action='store_true', help='用指定样本运行离线安装验收')
    parser.add_argument('--screenshot',type=Path,help='保存验收界面截图')
    args=parser.parse_args()
    if args.verify_workflow and not args.package:
        parser.error('请提供一个已标注、带相机标定的样本目录')
    W.QApplication.setAttribute(C.Qt.ApplicationAttribute.AA_DontUseNativeDialogs)
    C.QLocale.setDefault(C.QLocale('zh_CN'))
    app=W.QApplication(sys.argv[:1])
    app.setOrganizationName('CargoStudio')
    app.setApplicationName('CargoStudio')
    app.setApplicationDisplayName(TITLE)
    app.setDesktopFileName('cargo-studio')
    app.setWindowIcon(G.QIcon(str(Path(__file__).parent/'packaging/cargo-studio.png')))
    translators=[]
    for path in [Path(C.QLibraryInfo.path(C.QLibraryInfo.LibraryPath.TranslationsPath))/'qtbase_zh_CN.qm',
                 Path(__file__).parent/'upstream/zh_CN.qm']:
        tr=C.QTranslator(app)
        if tr.load(str(path)):
            app.installTranslator(tr)
            translators.append(tr)
    apply_style(app)
    if args.verify_workflow:
        from .diagnostics import verify
        return verify(app, Path(args.package), args.screenshot)
    workspace=args.workspace or Path(C.QStandardPaths.writableLocation(C.QStandardPaths.StandardLocation.AppDataLocation))/'工作区'
    window=Window(workspace,C.QSettings())
    window.show()
    if args.package:
        C.QTimer.singleShot(0,lambda:window.import_path(args.package))
    return app.exec()
