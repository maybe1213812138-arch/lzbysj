"""
应用入口：创建 Flask 应用、注册蓝图、挂载数据库连接生命周期。
启动方式见 README.md。
"""

from flask import Flask

from config import Config
import db


def create_app():
    app = Flask(__name__)
    app.config.from_object(Config)

    # 数据库连接跟随请求生命周期
    app.teardown_appcontext(db.close_conn)

    # 注册蓝图（按业务模块拆分）
    from blueprints.auth_bp import bp as auth_bp
    from blueprints.material_bp import bp as material_bp
    from blueprints.location_bp import bp as location_bp
    from blueprints.inbound_bp import bp as inbound_bp
    from blueprints.outbound_bp import bp as outbound_bp
    from blueprints.transfer_bp import bp as transfer_bp
    from blueprints.qc_bp import bp as qc_bp
    from blueprints.stocktake_bp import bp as stocktake_bp
    from blueprints.user_bp import bp as user_bp
    from blueprints.inventory_bp import bp as inventory_bp
    from blueprints.reports_bp import bp as reports_bp

    app.register_blueprint(auth_bp)
    app.register_blueprint(material_bp)
    app.register_blueprint(location_bp)
    app.register_blueprint(inbound_bp)
    app.register_blueprint(outbound_bp)
    app.register_blueprint(transfer_bp)
    app.register_blueprint(qc_bp)
    app.register_blueprint(stocktake_bp)
    app.register_blueprint(user_bp)
    app.register_blueprint(inventory_bp)
    app.register_blueprint(reports_bp)

    return app


app = create_app()

if __name__ == "__main__":
    # debug=True 仅开发期使用，答辩演示时建议关掉
    app.run(host="127.0.0.1", port=5000, debug=True)
